"""
Módulo de coleta completa de dados da impressora pela rede (sem driver Windows).

Coleta informações de quatro camadas independentes:
1. Conectividade (Ping ICMP) e portas (TCP 80, 443, 631, 9100 e UDP 161 SNMP).
2. Interface Web embarcada (EWS Epson HTTP/HTTPS).
3. SNMP (v2c com fallback v1) usando Printer-MIB e Host-Resources-MIB.
4. IPP/IPPS (porta 631) usando operação Get-Printer-Attributes (RFC 8010/8011).
"""

import asyncio
import datetime
import re
import socket
import ssl
import struct
import subprocess
from typing import Any

import requests
import urllib3
from bs4 import BeautifulSoup
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    get_cmd,
    walk_cmd,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ---------------------------------------------------------------------------
# 1. Conectividade, Portas e Certificado TLS
# ---------------------------------------------------------------------------

def testar_ping(ip: str) -> dict[str, Any]:
    """Executa ping ICMP no IP e extrai latências."""
    try:
        proc = subprocess.run(["ping", "-n", "3", "-w", "1000", ip], capture_output=True, timeout=10)
        saida = proc.stdout.decode("cp850", errors="replace").strip()
        ok = proc.returncode == 0
        # Extrai médias em ms (ex: "Mínimo = 3ms, Máximo = 4ms, Média = 3ms" ou "Average = 3ms")
        m_media = re.search(r"(?:M[eé]dia|Average)\s*=\s*(\d+)\s*ms", saida, re.IGNORECASE)
        media_ms = int(m_media.group(1)) if m_media else None
        resumo = " ".join(saida.splitlines()[-2:]) if saida else ""
        return {"ok": ok, "media_ms": media_ms, "resumo": resumo}
    except Exception as exc:
        return {"ok": False, "media_ms": None, "resumo": str(exc)}


def testar_portas_tcp(ip: str, timeout: float = 2.0) -> dict[str, dict[str, Any]]:
    """Testa as portas TCP padrão de impressoras."""
    definicoes = [
        (80, "HTTP (Web)"),
        (443, "HTTPS (Web Segura)"),
        (631, "IPP / IPPS (Impressão em Rede)"),
        (9100, "RAW / JetDirect (Porta 9100)"),
    ]
    resultado: dict[str, dict[str, Any]] = {}
    for porta, descricao in definicoes:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            aberta = sock.connect_ex((ip, porta)) == 0
        except OSError:
            aberta = False
        finally:
            sock.close()
        resultado[str(porta)] = {"porta": porta, "servico": descricao, "aberta": aberta}
    return resultado


def inspecionar_certificado_tls(ip: str, porta: int = 443) -> dict[str, Any]:
    """Lê metadados básicos do certificado TLS apresentado pela impressora."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, porta), timeout=3.0) as sock:
            with ctx.wrap_socket(sock, server_hostname=ip) as ssock:
                cert = ssock.getpeercert(binary_form=False)
                cipher = ssock.cipher()
                return {
                    "disponivel": True,
                    "protocolo": ssock.version(),
                    "cifra": cipher[0] if cipher else None,
                    "detalhes": cert or "Certificado autoassinado",
                }
    except Exception as exc:
        return {"disponivel": False, "erro": str(exc)}


# ---------------------------------------------------------------------------
# 2. Interface Web Embarcada (EWS Epson)
# ---------------------------------------------------------------------------

def _extrair_pares_web(html: str) -> tuple[str, dict[str, str], list[str]]:
    """Extrai título, pares chave-valor de tabelas e linhas soltas de um HTML."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()

    titulo = soup.title.string.strip() if soup.title and soup.title.string else ""
    pares: dict[str, str] = {}
    linhas: list[str] = []

    for tr in soup.find_all("tr"):
        celulas = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        celulas = [c for c in celulas if c]
        if len(celulas) == 2:
            chave = celulas[0].rstrip(":").strip()
            pares[chave] = celulas[1].strip()
        if celulas:
            linhas.append(" | ".join(celulas))

    if not linhas:
        texto = soup.get_text("\n", strip=True)
        linhas = [ln.strip() for ln in texto.splitlines() if ln.strip()]

    return titulo, pares, linhas


def coletar_web(ip: str) -> dict[str, Any]:
    """Coleta informações das páginas web internas da Epson."""
    endpoints = [
        "/PRESENTATION/HTML/TOP/PRTINFO.HTML",
        "/PRESENTATION/HTML/TOP/INDEX.HTML",
        "/PRESENTATION/ADVANCED/INFO_PRTINFO/TOP",
    ]
    sessao = requests.Session()
    sessao.headers.update({"User-Agent": "EpsonDiagSystem/2.0"})

    paginas: dict[str, Any] = {}
    rede_info: dict[str, str] = {}
    firmware_web: str | None = None
    cert_raiz_web: str | None = None

    for caminho in endpoints:
        url = f"https://{ip}{caminho}"
        try:
            resp = sessao.get(url, timeout=4.0, verify=False, allow_redirects=True)
            resp.encoding = "utf-8"
            titulo, pares, linhas = _extrair_pares_web(resp.text)
            paginas[caminho] = {
                "status": resp.status_code,
                "url_final": resp.url,
                "titulo": titulo,
                "pares": pares,
                "linhas": linhas[:60],
            }
            if caminho.endswith("PRTINFO.HTML"):
                rede_info.update(pares)
            if caminho.endswith("INDEX.HTML"):
                texto_unido = "\n".join(linhas)
                m_fw = re.search(r"Atualização de Firmware\s*\n\s*Versão Atual:\s*([^\s\n]+)", texto_unido)
                if m_fw:
                    firmware_web = m_fw.group(1).strip()
                m_cert = re.search(r"Actualize Certificado Raíz\s*\n\s*Versão Atual:\s*([^\s\n]+)", texto_unido)
                if m_cert:
                    cert_raiz_web = m_cert.group(1).strip()
        except Exception as exc:
            paginas[caminho] = {"erro": f"{type(exc).__name__}: {exc}"}

    return {
        "paginas": paginas,
        "rede_wifi": rede_info,
        "firmware_web": firmware_web,
        "certificado_raiz_web": cert_raiz_web,
    }


# ---------------------------------------------------------------------------
# 3. SNMP (Printer-MIB / Host-Resources-MIB)
# ---------------------------------------------------------------------------

def decodificar_hr_error_state(raw_bytes: bytes) -> list[dict[str, str]]:
    """Decodifica os bits de hrPrinterDetectedErrorState conforme RFC 2790."""
    mapa = [
        (0, "lowPaper", "Pouco papel na bandeja"),
        (1, "noPaper", "Sem papel na bandeja"),
        (2, "lowToner", "Nível de tinta baixo"),
        (3, "noToner", "Sem tinta"),
        (4, "doorOpen", "Tampa aberta"),
        (5, "jammed", "Atolamento de papel"),
        (6, "offline", "Impressora offline"),
        (7, "serviceRequested", "Serviço / manutenção solicitada (ex: almofada de tinta)"),
        (8, "inputTrayMissing", "Bandeja de entrada ausente"),
        (9, "outputTrayMissing", "Bandeja de saída ausente"),
        (10, "markerSupplyMissing", "Suprimento de tinta ausente"),
        (11, "outputNearFull", "Bandeja de saída quase cheia"),
        (12, "outputFull", "Bandeja de saída cheia"),
        (13, "inputTrayEmpty", "Bandeja de entrada vazia"),
        (14, "overduePreventiveMaint", "Manutenção preventiva vencida"),
    ]
    ativos: list[dict[str, str]] = []
    for bit_idx, codigo, descricao in mapa:
        byte_idx = bit_idx // 8
        bit_pos = 7 - (bit_idx % 8)
        if byte_idx < len(raw_bytes) and (raw_bytes[byte_idx] & (1 << bit_pos)):
            ativos.append({"codigo": codigo, "descricao": descricao})
    return ativos


async def _snmp_get(engine: SnmpEngine, target: UdpTransportTarget, mp_model: int, oid: str, community: str) -> Any:
    err_ind, err_stat, _, var_binds = await get_cmd(
        engine,
        CommunityData(community, mpModel=mp_model),
        target,
        ContextData(),
        ObjectType(ObjectIdentity(oid)),
    )
    if err_ind or err_stat or not var_binds:
        return None
    val = var_binds[0][1]
    if val.__class__.__name__ in ("NoSuchObject", "NoSuchInstance", "EndOfMibView"):
        return None
    return val


async def _snmp_walk(engine: SnmpEngine, target: UdpTransportTarget, mp_model: int, base_oid: str, community: str) -> list[tuple[str, Any]]:
    itens: list[tuple[str, Any]] = []
    async for err_ind, err_stat, _, var_binds in walk_cmd(
        engine,
        CommunityData(community, mpModel=mp_model),
        target,
        ContextData(),
        ObjectType(ObjectIdentity(base_oid)),
        lexicographicMode=False,
    ):
        if err_ind or err_stat:
            break
        for oid_obj, val in var_binds:
            itens.append((str(oid_obj), val))
    return itens


async def _coletar_snmp_async(ip: str, community: str) -> dict[str, Any]:
    engine = SnmpEngine()
    dados: dict[str, Any] = {"respondendo": False}
    try:
        target = await UdpTransportTarget.create((ip, 161), timeout=2.0, retries=1)
        mp_model = 1
        sys_descr = await _snmp_get(engine, target, mp_model, "1.3.6.1.2.1.1.1.0", community)
        if sys_descr is None:
            mp_model = 0
            sys_descr = await _snmp_get(engine, target, mp_model, "1.3.6.1.2.1.1.1.0", community)

        if sys_descr is None:
            return {"respondendo": False, "erro": "Sem resposta SNMP na porta UDP 161"}

        dados["respondendo"] = True
        dados["versao"] = "v2c" if mp_model == 1 else "v1"

        oids_escalares = {
            "sysDescr": "1.3.6.1.2.1.1.1.0",
            "sysUpTime": "1.3.6.1.2.1.1.3.0",
            "sysName": "1.3.6.1.2.1.1.5.0",
            "hrDeviceDescr": "1.3.6.1.2.1.25.3.2.1.3.1",
            "hrPrinterStatus": "1.3.6.1.2.1.25.3.5.1.1.1",
            "hrPrinterDetectedErrorState": "1.3.6.1.2.1.25.3.5.1.2.1",
            "prtGeneralPrinterName": "1.3.6.1.2.1.43.5.1.1.16.1",
            "prtGeneralSerialNumber": "1.3.6.1.2.1.43.5.1.1.17.1",
        }
        escalares: dict[str, Any] = {}
        for nome, oid in oids_escalares.items():
            val = await _snmp_get(engine, target, mp_model, oid, community)
            if nome == "hrPrinterDetectedErrorState" and val is not None:
                raw = bytes(val)
                escalares[nome] = {"hex": raw.hex(), "bits_ativos": decodificar_hr_error_state(raw)}
            elif nome == "sysUpTime" and val is not None:
                # sysUpTime vem em centésimos de segundo (TimeTicks)
                try:
                    ticks = int(val)
                    escalares[nome] = ticks // 100
                except Exception:
                    escalares[nome] = str(val)
            else:
                escalares[nome] = str(val) if val is not None else None
        dados["escalares"] = escalares

        tabelas_oids = {
            "prtMarkerLifeCount": "1.3.6.1.2.1.43.10.2.1.4",
            "prtMarkerPowerOnCount": "1.3.6.1.2.1.43.10.2.1.5",
            "prtConsoleDisplayBufferText": "1.3.6.1.2.1.43.16.5.1.2",
            "prtAlertSeverityLevel": "1.3.6.1.2.1.43.18.1.1.2",
            "prtAlertCode": "1.3.6.1.2.1.43.18.1.1.7",
            "prtAlertDescription": "1.3.6.1.2.1.43.18.1.1.8",
            "prtInputDimUnit": "1.3.6.1.2.1.43.8.2.1.3",
            "prtInputMediaDimFeedDirDeclared": "1.3.6.1.2.1.43.8.2.1.4",
            "prtInputMediaDimXFeedDirDeclared": "1.3.6.1.2.1.43.8.2.1.5",
            "prtInputMediaDimFeedDirChosen": "1.3.6.1.2.1.43.8.2.1.6",
            "prtInputMediaDimXFeedDirChosen": "1.3.6.1.2.1.43.8.2.1.7",
            "prtInputMaxCapacity": "1.3.6.1.2.1.43.8.2.1.9",
            "prtInputCurrentLevel": "1.3.6.1.2.1.43.8.2.1.10",
            "prtInputMediaName": "1.3.6.1.2.1.43.8.2.1.12",
            "prtInputName": "1.3.6.1.2.1.43.8.2.1.13",
            "prtMarkerSuppliesDescription": "1.3.6.1.2.1.43.11.1.1.6",
            "prtMarkerSuppliesMaxCapacity": "1.3.6.1.2.1.43.11.1.1.8",
            "prtMarkerSuppliesLevel": "1.3.6.1.2.1.43.11.1.1.9",
            "epsonEnterpriseCounter": "1.3.6.1.4.1.1248.1.2.2.27.1.1.5",
        }
        tabelas: dict[str, list[dict[str, str]]] = {}
        for nome, oid in tabelas_oids.items():
            rows = await _snmp_walk(engine, target, mp_model, oid, community)
            tabelas[nome] = [{"oid": o, "valor": str(v)} for o, v in rows]
        dados["tabelas"] = tabelas
    except Exception as exc:
        dados["erro"] = f"{type(exc).__name__}: {exc}"
    finally:
        engine.close_dispatcher()

    return dados


def coletar_snmp(ip: str, community: str = "public") -> dict[str, Any]:
    """Wrapper síncrono para coleta SNMP."""
    return asyncio.run(_coletar_snmp_async(ip, community))


# ---------------------------------------------------------------------------
# 4. IPP / IPPS (Porta 631)
# ---------------------------------------------------------------------------

def _construir_ipp_request(printer_uri: str, request_id: int = 1) -> bytes:
    buf = bytearray()
    buf.extend(struct.pack(">BBHI", 2, 0, 0x000B, request_id))  # IPP 2.0, Get-Printer-Attributes
    buf.append(0x01)  # operation-attributes-tag

    def add_attr(tag: int, name: str, value: bytes) -> None:
        nb = name.encode("utf-8")
        buf.append(tag)
        buf.extend(struct.pack(">H", len(nb)))
        buf.extend(nb)
        buf.extend(struct.pack(">H", len(value)))
        buf.extend(value)

    add_attr(0x47, "attributes-charset", b"utf-8")
    add_attr(0x48, "attributes-natural-language", b"en")
    add_attr(0x45, "printer-uri", printer_uri.encode("utf-8"))
    add_attr(0x44, "requested-attributes", b"all")
    buf.append(0x03)  # end-of-attributes-tag
    return bytes(buf)


def _decodificar_ipp_resposta(data: bytes) -> dict[str, Any]:
    if len(data) < 8:
        return {"erro": "Resposta IPP inválida ou incompleta"}

    ver_major, ver_minor, status_code, req_id = struct.unpack(">BBHI", data[:8])
    pos = 8
    atributos: dict[str, list[Any]] = {}
    nome_atual: str | None = None

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:
            break
        if tag in (0x01, 0x02, 0x04, 0x05):
            nome_atual = None
            continue

        if pos + 2 > len(data):
            break
        name_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        name = data[pos : pos + name_len].decode("utf-8", errors="replace")
        pos += name_len

        if pos + 2 > len(data):
            break
        val_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        raw_val = data[pos : pos + val_len]
        pos += val_len

        if name:
            nome_atual = name

        if tag in (0x21, 0x23):
            val: Any = struct.unpack(">i", raw_val)[0] if len(raw_val) == 4 else raw_val.hex()
        elif tag == 0x22:
            val = bool(raw_val[0]) if raw_val else False
        elif tag in (0x35, 0x36) and len(raw_val) >= 4:
            l1 = struct.unpack(">H", raw_val[:2])[0]
            lang = raw_val[2 : 2 + l1].decode("utf-8", errors="replace")
            l2 = struct.unpack(">H", raw_val[2 + l1 : 4 + l1])[0]
            txt = raw_val[4 + l1 : 4 + l1 + l2].decode("utf-8", errors="replace")
            val = f"{txt} ({lang})"
        elif tag in (0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49, 0x4A):
            val = raw_val.decode("utf-8", errors="replace")
        elif tag == 0x34:
            val = "<collection>"
        elif tag == 0x37:
            continue
        else:
            val = raw_val.decode("utf-8", errors="replace") if all(32 <= b < 127 for b in raw_val) else raw_val.hex()

        if nome_atual:
            atributos.setdefault(nome_atual, []).append(val)

    return {
        "ok": True,
        "versao": f"{ver_major}.{ver_minor}",
        "status_code": f"0x{status_code:04x}",
        "request_id": req_id,
        "atributos": atributos,
    }


def coletar_ipp(ip: str) -> dict[str, Any]:
    """Consulta Get-Printer-Attributes via IPPS (TLS) e fallback IPP."""
    caminhos = ["/ipp/print", "/ipp/printer", "/"]
    esquemas = ["https", "http"]
    ultimo_erro = "Sem resposta IPP"

    for esquema in esquemas:
        for caminho in caminhos:
            url = f"{esquema}://{ip}:631{caminho}"
            uri = f"{'ipps' if esquema == 'https' else 'ipp'}://{ip}:631{caminho}"
            payload = _construir_ipp_request(uri)
            try:
                resp = requests.post(
                    url,
                    data=payload,
                    headers={"Content-Type": "application/ipp", "User-Agent": "EpsonDiagSystem/2.0"},
                    timeout=5.0,
                    verify=False,
                )
                if resp.status_code == 200 and len(resp.content) >= 8:
                    dec = _decodificar_ipp_resposta(resp.content)
                    dec["endpoint"] = url
                    dec["exige_tls"] = esquema == "https"
                    return dec
                ultimo_erro = f"HTTP {resp.status_code} em {url}"
            except Exception as exc:
                ultimo_erro = f"{type(exc).__name__}: {exc}"

    return {"ok": False, "erro": ultimo_erro}


def coletar_tudo(ip: str, community: str = "public") -> dict[str, Any]:
    """Executa todas as coletas de diagnóstico de rede para o IP informado."""
    return {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "ip": ip,
        "conectividade": {
            "ping": testar_ping(ip),
            "portas_tcp": testar_portas_tcp(ip),
            "tls": inspecionar_certificado_tls(ip),
        },
        "web": coletar_web(ip),
        "snmp": coletar_snmp(ip, community=community),
        "ipp": coletar_ipp(ip),
    }
