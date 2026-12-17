"""
Script de diagnóstico de rede para impressora Epson EcoTank L4260.

Executa verificações diretas pela rede (sem driver do Windows):
1. Conectividade (ping) e portas (TCP 80, 443, 631, 9100 e UDP 161 SNMP).
2. Coleta de páginas web internas (HTTP/HTTPS) da interface Epson.
3. Coleta via SNMP (v2c com fallback v1, community "public") da Printer-MIB e Host-Resources-MIB.
4. Requisição IPP Get-Printer-Attributes na porta 631 com decodificação completa.
"""

import argparse
import asyncio
import re
import socket
import struct
import subprocess
import sys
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
# 1. Conectividade e Portas
# ---------------------------------------------------------------------------

def testar_ping(ip: str) -> tuple[bool, str]:
    """Executa ping no IP informado usando o utilitário do sistema."""
    try:
        proc = subprocess.run(
            ["ping", "-n", "2", "-w", "1000", ip],
            capture_output=True,
            timeout=10,
        )
        ok = proc.returncode == 0
        saida = proc.stdout.decode("cp850", errors="replace").strip()
        resumo = " ".join(saida.splitlines()[-2:]) if saida else ""
        return ok, resumo
    except Exception as exc:
        return False, f"Erro ao executar ping: {exc}"


def testar_porta_tcp(ip: str, porta: int, timeout: float = 2.0) -> bool:
    """Testa se uma porta TCP está acessível."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((ip, porta)) == 0
    except OSError:
        return False
    finally:
        sock.close()


async def testar_porta_udp_snmp(ip: str, community: str = "public") -> tuple[bool, str]:
    """Testa a porta UDP 161 enviando um SNMP GetRequest real para sysDescr."""
    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create((ip, 161), timeout=2.0, retries=1)
        err_ind, err_stat, _, var_binds = await get_cmd(
            engine,
            CommunityData(community, mpModel=1),
            target,
            ContextData(),
            ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")),
        )
        if not err_ind and not err_stat and var_binds:
            return True, str(var_binds[0][1])
        # Fallback para SNMP v1
        err_ind, err_stat, _, var_binds = await get_cmd(
            engine,
            CommunityData(community, mpModel=0),
            target,
            ContextData(),
            ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")),
        )
        if not err_ind and not err_stat and var_binds:
            return True, f"(v1) {var_binds[0][1]}"
        return False, f"Sem resposta SNMP ({err_ind or err_stat})"
    except Exception as exc:
        return False, f"Erro UDP/SNMP: {exc}"
    finally:
        engine.close_dispatcher()


# ---------------------------------------------------------------------------
# 2. Página Web / Informações Internas Epson
# ---------------------------------------------------------------------------

ENDPOINTS_EPSON = [
    "/PRESENTATION/HTML/TOP/PRTINFO.HTML",
    "/PRESENTATION/HTML/TOP/INDEX.HTML",
    "/PRESENTATION/ADVANCED/INFO_PRTINFO/TOP",
    "/PRESENTATION/AIRPRINT/TOP/INDEX.HTML",
    "/",
]


def extrair_texto_limpo(html: str) -> list[str]:
    """Extrai linhas de texto e pares chave-valor legíveis de um HTML."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()

    linhas: list[str] = []
    # Tenta capturar pares de tabelas primeiro
    for tr in soup.find_all("tr"):
        celulas = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        celulas = [c for c in celulas if c]
        if celulas:
            linhas.append(" | ".join(celulas))

    # Captura também definições dt/dd ou textos gerais caso não haja tabelas
    if not linhas:
        texto = soup.get_text("\n", strip=True)
        linhas = [ln.strip() for ln in texto.splitlines() if ln.strip()]

    # Remove duplicatas preservando ordem
    vistos: set[str] = set()
    resultado: list[str] = []
    for ln in linhas:
        if ln not in vistos:
            vistos.add(ln)
            resultado.append(ln)
    return resultado


def coletar_paginas_web(ip: str) -> dict[str, Any]:
    """Consulta endpoints HTTP e HTTPS padrão da Epson."""
    resultados: dict[str, Any] = {}
    sessao = requests.Session()
    sessao.headers.update({"User-Agent": "EpsonDiag/1.0"})

    for esquema in ("https", "http"):
        for caminho in ENDPOINTS_EPSON:
            url = f"{esquema}://{ip}{caminho}"
            try:
                resp = sessao.get(url, timeout=4.0, verify=False, allow_redirects=True)
                resp.encoding = "utf-8"
                titulo = ""
                soup = BeautifulSoup(resp.text, "html.parser")
                if soup.title and soup.title.string:
                    titulo = soup.title.string.strip()

                frames = [f.get("src") for f in soup.find_all(["frame", "iframe"]) if f.get("src")]
                linhas = extrair_texto_limpo(resp.text)
                resultados[url] = {
                    "status": resp.status_code,
                    "url_final": resp.url,
                    "titulo": titulo,
                    "frames": frames,
                    "linhas": linhas[:80],
                }
            except Exception as exc:
                resultados[url] = {"erro": f"{type(exc).__name__}: {exc}"}

    return resultados


# ---------------------------------------------------------------------------
# 3. Coleta via SNMP (Printer-MIB / Host-Resources-MIB)
# ---------------------------------------------------------------------------

def decodificar_hr_error_state(raw_bytes: bytes) -> list[str]:
    """Decodifica os bits de hrPrinterDetectedErrorState conforme RFC 2790."""
    flags_nomes = [
        (0, "lowPaper (Pouco papel)"),
        (1, "noPaper (Sem papel)"),
        (2, "lowToner (Pouco toner/tinta)"),
        (3, "noToner (Sem toner/tinta)"),
        (4, "doorOpen (Tampa aberta)"),
        (5, "jammed (Atolamento de papel)"),
        (6, "offline (Offline)"),
        (7, "serviceRequested (Serviço/manutenção solicitada)"),
        (8, "inputTrayMissing (Bandeja de entrada ausente)"),
        (9, "outputTrayMissing (Bandeja de saída ausente)"),
        (10, "markerSupplyMissing (Suprimento ausente)"),
        (11, "outputNearFull (Saída quase cheia)"),
        (12, "outputFull (Saída cheia)"),
        (13, "inputTrayEmpty (Bandeja de entrada vazia)"),
        (14, "overduePreventiveMaint (Manutenção preventiva vencida)"),
    ]
    ativos: list[str] = []
    for bit_idx, nome in flags_nomes:
        byte_idx = bit_idx // 8
        bit_pos = 7 - (bit_idx % 8)
        if byte_idx < len(raw_bytes) and (raw_bytes[byte_idx] & (1 << bit_pos)):
            ativos.append(nome)
    return ativos


async def snmp_get(engine: SnmpEngine, target: UdpTransportTarget, mp_model: int, oid: str, community: str) -> Any:
    """Executa um SNMP GET único."""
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


async def snmp_walk(engine: SnmpEngine, target: UdpTransportTarget, mp_model: int, base_oid: str, community: str) -> list[tuple[str, Any]]:
    """Executa um SNMP WALK sob um OID base."""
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


async def coletar_snmp(ip: str, community: str = "public") -> dict[str, Any]:
    """Coleta OIDs padrão de impressora via SNMP v2c (com fallback v1)."""
    engine = SnmpEngine()
    dados: dict[str, Any] = {}
    try:
        target = await UdpTransportTarget.create((ip, 161), timeout=2.0, retries=1)

        # Detecta se v2c responde; caso contrário usa v1
        mp_model = 1
        teste = await snmp_get(engine, target, mp_model, "1.3.6.1.2.1.1.1.0", community)
        if teste is None:
            mp_model = 0
            teste = await snmp_get(engine, target, mp_model, "1.3.6.1.2.1.1.1.0", community)
        dados["snmp_versao"] = "v2c" if mp_model == 1 else "v1"

        oids_escalares = {
            "sysDescr": "1.3.6.1.2.1.1.1.0",
            "sysName": "1.3.6.1.2.1.1.5.0",
            "hrDeviceDescr": "1.3.6.1.2.1.25.3.2.1.3.1",
            "hrPrinterStatus": "1.3.6.1.2.1.25.3.5.1.1.1",
            "hrPrinterDetectedErrorState": "1.3.6.1.2.1.25.3.5.1.2.1",
            "prtGeneralPrinterName": "1.3.6.1.2.1.43.5.1.1.16.1",
            "prtGeneralSerialNumber": "1.3.6.1.2.1.43.5.1.1.17.1",
        }

        escalares: dict[str, Any] = {}
        for nome, oid in oids_escalares.items():
            val = await snmp_get(engine, target, mp_model, oid, community)
            if nome == "hrPrinterDetectedErrorState" and val is not None:
                raw = bytes(val)
                escalares[nome] = {
                    "hex": raw.hex(),
                    "bits_ativos": decodificar_hr_error_state(raw),
                }
            else:
                escalares[nome] = str(val) if val is not None else None
        dados["escalares"] = escalares

        # Walk nas tabelas relevantes
        tabelas = {
            "prtMarkerLifeCount": "1.3.6.1.2.1.43.10.2.1.4",
            "prtConsoleDisplayBufferText": "1.3.6.1.2.1.43.16.5.1.2",
            "prtAlertSeverityLevel": "1.3.6.1.2.1.43.18.1.1.2",
            "prtAlertTrainingLevel": "1.3.6.1.2.1.43.18.1.1.3",
            "prtAlertGroup": "1.3.6.1.2.1.43.18.1.1.4",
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
        }
        dados["tabelas"] = {}
        for nome, oid in tabelas.items():
            walk_res = await snmp_walk(engine, target, mp_model, oid, community)
            dados["tabelas"][nome] = [(o, str(v)) for o, v in walk_res]

    except Exception as exc:
        dados["erro"] = f"{type(exc).__name__}: {exc}"
    finally:
        engine.close_dispatcher()

    return dados


# ---------------------------------------------------------------------------
# 4. Teste IPP (Porta 631 - Get-Printer-Attributes)
# ---------------------------------------------------------------------------

def construir_ipp_get_printer_attributes(printer_uri: str, request_id: int = 1) -> bytes:
    """Constrói uma requisição IPP/2.0 Get-Printer-Attributes (RFC 8010/8011)."""
    buf = bytearray()
    # Version 2.0 (0x02, 0x00), Operation Get-Printer-Attributes (0x000B), Request ID
    buf += struct.pack(">BBHI", 2, 0, 0x000B, request_id)
    # Operation attributes tag (0x01)
    buf.append(0x01)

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
    # End of attributes tag (0x03)
    buf.append(0x03)
    return bytes(buf)


def decodificar_ipp_resposta(data: bytes) -> dict[str, Any]:
    """Decodifica uma resposta IPP binária para dicionário de atributos."""
    if len(data) < 8:
        return {"erro": "Resposta IPP muito curta"}

    ver_major, ver_minor, status_code, req_id = struct.unpack(">BBHI", data[:8])
    pos = 8
    atributos: dict[str, list[Any]] = {}
    nome_atual: str | None = None

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:  # end-of-attributes-tag
            break
        if tag in (0x01, 0x02, 0x04, 0x05):  # delimiter tags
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

        # Interpreta valor pelo value-tag
        if tag in (0x21, 0x23):  # integer / enum
            val: Any = struct.unpack(">i", raw_val)[0] if len(raw_val) == 4 else raw_val.hex()
        elif tag == 0x22:  # boolean
            val = bool(raw_val[0]) if raw_val else False
        elif tag in (0x35, 0x36):  # textWithLanguage / nameWithLanguage
            if len(raw_val) >= 4:
                l1 = struct.unpack(">H", raw_val[:2])[0]
                lang = raw_val[2 : 2 + l1].decode("utf-8", errors="replace")
                l2 = struct.unpack(">H", raw_val[2 + l1 : 4 + l1])[0]
                txt = raw_val[4 + l1 : 4 + l1 + l2].decode("utf-8", errors="replace")
                val = f"{txt} ({lang})"
            else:
                val = raw_val.decode("utf-8", errors="replace")
        elif tag in (0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49, 0x4A):  # strings/keywords/uris
            val = raw_val.decode("utf-8", errors="replace")
        elif tag == 0x34:  # begCollection
            val = "<collection>"
        elif tag == 0x37:  # endCollection
            continue
        elif tag == 0x4A:
            val = raw_val.decode("utf-8", errors="replace")
        else:
            val = raw_val.decode("utf-8", errors="replace") if all(32 <= b < 127 for b in raw_val) else raw_val.hex()

        if nome_atual:
            atributos.setdefault(nome_atual, []).append(val)

    return {
        "versao": f"{ver_major}.{ver_minor}",
        "status_code": f"0x{status_code:04x}",
        "request_id": req_id,
        "atributos": atributos,
    }


def testar_ipp(ip: str) -> dict[str, Any]:
    """Envia Get-Printer-Attributes via HTTP/HTTPS na porta 631."""
    caminhos = ["/ipp/print", "/ipp/printer", "/"]
    esquemas = ["https", "http"]
    last_err = "HTTP != 200"
    for esquema in esquemas:
        for caminho in caminhos:
            url = f"{esquema}://{ip}:631{caminho}"
            uri = f"{'ipps' if esquema == 'https' else 'ipp'}://{ip}:631{caminho}"
            payload = construir_ipp_get_printer_attributes(uri)
            try:
                resp = requests.post(
                    url,
                    data=payload,
                    headers={"Content-Type": "application/ipp", "User-Agent": "EpsonDiag/1.0"},
                    timeout=5.0,
                    verify=False,
                )
                if resp.status_code == 200 and len(resp.content) >= 8:
                    dec = decodificar_ipp_resposta(resp.content)
                    dec["endpoint"] = url
                    return dec
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
    return {"erro": f"Nenhum endpoint IPP respondeu com sucesso ({last_err})"}


# ---------------------------------------------------------------------------
# Execução Principal e Impressão do Diagnóstico
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Diagnóstico de rede Epson L4260")
    parser.add_argument("--ip", required=True, help="Endereço IP da impressora na rede local")
    args = parser.parse_args()
    ip = args.ip

    print(f"=== DIAGNÓSTICO DE REDE EPSON L4260 ({ip}) ===\n")

    # 1. Conectividade e Portas
    print("--- 1. CONECTIVIDADE E PORTAS ---")
    ping_ok, ping_msg = testar_ping(ip)
    print(f"Ping: {'OK' if ping_ok else 'FALHOU'} | {ping_msg}")
    for porta, desc in [(80, "HTTP/Web"), (443, "HTTPS"), (631, "IPP"), (9100, "RAW")]:
        aberta = testar_porta_tcp(ip, porta)
        print(f"TCP {porta} ({desc}): {'ABERTA' if aberta else 'FECHADA'}")
    udp_ok, udp_msg = asyncio.run(testar_porta_udp_snmp(ip))
    print(f"UDP 161 (SNMP): {'ABERTA/RESPONDENDO' if udp_ok else 'SEM RESPOSTA'} | {udp_msg}\n")

    # 2. Página Web
    print("--- 2. INTERFACE WEB (HTTP/HTTPS) ---")
    web = coletar_paginas_web(ip)
    for url, info in web.items():
        if "erro" in info:
            print(f"[ERRO] {url} -> {info['erro']}")
        else:
            print(f"[{info['status']}] {url} (final: {info['url_final']}) | Título: {info['titulo']}")
            if info["frames"]:
                print(f"  Frames: {info['frames']}")
            for ln in info["linhas"][:35]:
                print(f"  | {ln}")
    print()

    # 3. SNMP
    print("--- 3. COLETA SNMP (Printer-MIB / Host-Resources-MIB) ---")
    snmp = asyncio.run(coletar_snmp(ip))
    print(f"Versão SNMP usada: {snmp.get('snmp_versao')}")
    if "erro" in snmp:
        print(f"Erro SNMP: {snmp['erro']}")
    else:
        print("Escalares:")
        for k, v in snmp.get("escalares", {}).items():
            print(f"  {k}: {v}")
        print("Tabelas:")
        for nome, rows in snmp.get("tabelas", {}).items():
            if rows:
                print(f"  {nome}:")
                for o, v in rows:
                    print(f"    {o} = {v}")
            else:
                print(f"  {nome}: <vazio>")
    print()

    # 4. IPP
    print("--- 4. TESTE IPP (PORTA 631 - Get-Printer-Attributes) ---")
    ipp = testar_ipp(ip)
    if "erro" in ipp:
        print(f"Erro IPP: {ipp['erro']}")
    else:
        print(f"Endpoint: {ipp.get('endpoint')} | Versão IPP: {ipp.get('versao')} | Status: {ipp.get('status_code')}")
        attrs = ipp.get("atributos", {})
        chaves_principais = [
            "printer-name",
            "printer-make-and-model",
            "printer-firmware-name",
            "printer-firmware-string-version",
            "printer-firmware-version",
            "printer-state",
            "printer-state-reasons",
            "printer-state-message",
            "media-default",
            "media-ready",
            "media-supported",
            "media-size-supported",
            "printer-alert",
            "printer-alert-description",
        ]
        for k in chaves_principais:
            if k in attrs:
                print(f"  {k}: {attrs[k]}")

        # Análise específica A4 vs Carta
        media_def = attrs.get("media-default", [])
        media_ready = attrs.get("media-ready", [])
        media_sup = attrs.get("media-supported", [])
        print("\nComparação A4 vs Carta (IPP):")
        print(f"  media-default = {media_def}")
        print(f"  media-ready   = {media_ready}")
        print(f"  Contém A4 (iso_a4_210x297mm) em supported? {'iso_a4_210x297mm' in media_sup}")
        print(f"  Contém Carta (na_letter_8.5x11in) em supported? {'na_letter_8.5x11in' in media_sup}")


if __name__ == "__main__":
    main()
