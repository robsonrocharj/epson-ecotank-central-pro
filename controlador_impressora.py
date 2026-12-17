"""
Módulo de controle, leitura profunda proprietária Epson e operações de escrita.

Reúne:
1. Leitura e escrita das configurações da impressora no Windows (tamanho de papel,
   duplex, cor, limpeza de fila de impressão).
2. Integração com `vendor/epson_print_conf/epson_print_conf.py` (Wi-Fi SNMP e USB):
   - Leitura profunda do protocolo proprietário @BDC (almofadas, firmware, status interno).
   - Listagem de impressoras Epson conectadas via cabo USB (--list-usb).
   - Operações de escrita suportadas (timer de desligamento, reset de contadores de
     almofada de tinta com opção de simulação dry-run).
"""

import ast
import json
import pathlib
import socket
import struct
import subprocess
import sys
from typing import Any

import requests
import urllib3
from epson_escp2 import EpsonEscp2
from pyprintlpr import LprClient

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


BASE_DIR = pathlib.Path(__file__).resolve().parent
EPSON_CONF_SCRIPT = BASE_DIR / "vendor" / "epson_print_conf" / "epson_print_conf.py"

# Perfil compatível no epson_print_conf para a família L4260 (mesma família EcoTank da L4160)
MODELO_PADRAO_EPSON_CONF = "L4160"


# ---------------------------------------------------------------------------
# 1. Controle da Impressora no Windows (Leitura e Escrita)
# ---------------------------------------------------------------------------

def _executar_powershell(script: str, timeout: int = 15) -> tuple[bool, str, str]:
    """Executa um trecho PowerShell e retorna (sucesso, stdout, stderr)."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            timeout=timeout,
        )
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        return proc.returncode == 0, out, err
    except Exception as exc:
        return False, "", str(exc)


def listar_impressoras_windows() -> list[dict[str, Any]]:
    """Lista impressoras instaladas no Windows com suas configurações de papel."""
    ps = r"""
    $ErrorActionPreference = 'SilentlyContinue'
    $lista = Get-Printer | ForEach-Object {
        $p = $_
        $cfg = Get-PrintConfiguration -PrinterName $p.Name
        $jobs = @(Get-PrintJob -PrinterName $p.Name).Count
        [PSCustomObject]@{
            nome = $p.Name
            porta = $p.PortName
            driver = $p.DriverName
            status = [string]$p.PrinterStatus
            papel = if ($cfg) { [string]$cfg.PaperSize } else { 'Desconhecido' }
            duplex = if ($cfg) { [string]$cfg.DuplexingMode } else { 'Desconhecido' }
            cor = if ($cfg) { [bool]$cfg.Color } else { $null }
            trabalhos_na_fila = $jobs
        }
    }
    $lista | ConvertTo-Json -Depth 4
    """
    ok, out, _ = _executar_powershell(ps)
    if not ok or not out:
        return []
    try:
        dados = json.loads(out)
        if isinstance(dados, dict):
            return [dados]
        return dados if isinstance(dados, list) else []
    except json.JSONDecodeError:
        return []


def alterar_config_windows(
    nome_impressora: str,
    tamanho_papel: str | None = None,
    duplex: str | None = None,
    cor: bool | None = None,
) -> dict[str, Any]:
    """Altera as configurações padrão da fila de impressão no Windows."""
    if not nome_impressora:
        return {"ok": False, "mensagem": "Nome da impressora não informado."}

    # Validação de valores permitidos para evitar injeção de comando
    papeis_validos = {"A4", "Letter", "Legal", "A5", "A6"}
    duplex_validos = {"OneSided", "TwoSidedLongEdge", "TwoSidedShortEdge"}

    args = [f"-PrinterName '{nome_impressora.replace(chr(39), chr(39)*2)}'"]
    if tamanho_papel:
        if tamanho_papel not in papeis_validos:
            return {"ok": False, "mensagem": f"Tamanho de papel inválido: {tamanho_papel}"}
        args.append(f"-PaperSize '{tamanho_papel}'")
    if duplex:
        if duplex not in duplex_validos:
            return {"ok": False, "mensagem": f"Modo duplex inválido: {duplex}"}
        args.append(f"-DuplexingMode '{duplex}'")
    if cor is not None:
        args.append(f"-Color:${'true' if cor else 'false'}")

    cmd = "Set-PrintConfiguration " + " ".join(args)
    ok, out, err = _executar_powershell(cmd)
    if ok:
        return {
            "ok": True,
            "mensagem": f"Configuração aplicada com sucesso na fila '{nome_impressora}'.",
            "detalhe": out,
        }
    return {
        "ok": False,
        "mensagem": f"Falha ao alterar configuração no Windows: {err or out}",
    }


def limpar_fila_windows(nome_impressora: str) -> dict[str, Any]:
    """Cancela todos os trabalhos pendentes na fila de impressão do Windows."""
    if not nome_impressora:
        return {"ok": False, "mensagem": "Nome da impressora não informado."}
    nome_esc = nome_impressora.replace("'", "''")
    ps = f"Get-PrintJob -PrinterName '{nome_esc}' | Remove-PrintJob"
    ok, out, err = _executar_powershell(ps)
    if ok:
        return {"ok": True, "mensagem": f"Fila da impressora '{nome_impressora}' limpa com sucesso."}
    return {"ok": False, "mensagem": f"Erro ao limpar fila: {err or out}"}


# ---------------------------------------------------------------------------
# 2. Ponte com epson_print_conf (Protocolo Proprietário @BDC - Wi-Fi e USB)
# ---------------------------------------------------------------------------

def _rodar_epson_conf(args: list[str], timeout: int = 25) -> dict[str, Any]:
    """Executa o script vendor/epson_print_conf/epson_print_conf.py."""
    if not EPSON_CONF_SCRIPT.exists():
        return {"ok": False, "erro": f"Script não encontrado em {EPSON_CONF_SCRIPT}"}

    cmd = [sys.executable, str(EPSON_CONF_SCRIPT)] + args
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        return {
            "ok": proc.returncode == 0,
            "codigo": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "erro": "Tempo esgotado ao comunicar com a impressora."}
    except Exception as exc:
        return {"ok": False, "erro": str(exc)}


def listar_dispositivos_usb() -> dict[str, Any]:
    """Lista impressoras Epson conectadas via cabo USB."""
    res = _rodar_epson_conf(["--list-usb"], timeout=10)
    return {
        "ok": res.get("ok", False),
        "saida": res.get("stdout", ""),
        "erro": res.get("stderr") or res.get("erro", ""),
    }


def ler_epson_proprietario(
    ip: str | None = None,
    usar_usb: bool = False,
    modelo: str = MODELO_PADRAO_EPSON_CONF,
) -> dict[str, Any]:
    """
    Executa leitura profunda (@BDC ST2 + SNMP privado Epson ou USB D4).

    Retorna dicionário parseado quando possível, além da saída bruta.
    """
    args = ["-m", modelo, "-i"]
    if usar_usb:
        args.append("--usb")
    elif ip:
        args.extend(["-a", ip])
    else:
        return {"ok": False, "erro": "Informe o IP ou selecione conexão USB."}

    res = _rodar_epson_conf(args, timeout=25)
    stdout = res.get("stdout", "")
    dados_parseados = None
    if stdout.startswith("{"):
        try:
            dados_parseados = ast.literal_eval(stdout)
        except Exception:
            dados_parseados = None

    return {
        "ok": res.get("ok", False),
        "modo": "USB" if usar_usb else "Wi-Fi (SNMP)",
        "modelo_perfil": modelo,
        "dados": dados_parseados,
        "saida_bruta": stdout,
        "erro": res.get("stderr") or res.get("erro", ""),
    }


def executar_acao_epson(
    acao: str,
    ip: str | None = None,
    usar_usb: bool = False,
    modelo: str = MODELO_PADRAO_EPSON_CONF,
    dry_run: bool = True,
    valor_minutos: int | None = None,
) -> dict[str, Any]:
    """
    Executa operações de escrita/manutenção suportadas pelo epson_print_conf.

    Ações suportadas:
    - 'temp_reset_waste_ink': Reset temporário do contador de almofada.
    - 'reset_waste_ink': Zerar contadores da almofada de tinta (para manutenção).
    - 'write_poweroff_timer': Alterar/desativar timer de desligamento automático.
    """
    args = ["-m", modelo]
    if usar_usb:
        args.append("--usb")
    elif ip:
        args.extend(["-a", ip])
    else:
        return {"ok": False, "erro": "Informe o IP ou selecione conexão USB."}

    if acao == "temp_reset_waste_ink":
        args.append("--temp_reset_waste_ink")
    elif acao == "reset_waste_ink":
        args.append("--reset_waste_ink")
    elif acao == "write_poweroff_timer":
        if valor_minutos is None or valor_minutos < 0 or valor_minutos > 65535:
            return {"ok": False, "erro": "Informe um valor entre 0 e 65535 (65535 desativa o desligamento automático)."}
        args.extend(["--write-poweroff-timer", str(valor_minutos)])
    else:
        return {"ok": False, "erro": f"Ação não suportada: {acao}"}

    if dry_run:
        args.append("--dry-run")

    res = _rodar_epson_conf(args, timeout=30)
    return {
        "ok": res.get("ok", False),
        "acao": acao,
        "modo": "USB" if usar_usb else "Wi-Fi (SNMP)",
        "dry_run": dry_run,
        "saida": res.get("stdout", ""),
        "erro": res.get("stderr") or res.get("erro", ""),
    }


def ler_eeprom_epson(
    enderecos: str = "",
    faixa_inicio: str = "",
    faixa_fim: str = "",
    ip: str | None = None,
    usar_usb: bool = False,
    modelo: str = MODELO_PADRAO_EPSON_CONF,
) -> dict[str, Any]:
    """Lê endereços específicos (-R) ou realiza dump de faixa (-e) da EEPROM via epson_print_conf."""
    args = ["-m", modelo]
    if usar_usb:
        args.append("--usb")
    elif ip:
        args.extend(["-a", ip])
    else:
        return {"ok": False, "erro": "Informe o IP ou selecione conexão USB."}

    if enderecos.strip():
        args.extend(["-R", enderecos.strip()])
    elif faixa_inicio.strip() and faixa_fim.strip():
        args.extend(["-e", faixa_inicio.strip(), faixa_fim.strip()])
    else:
        return {"ok": False, "erro": "Informe endereços (-R) ou faixa início/fim (-e)."}

    res = _rodar_epson_conf(args, timeout=30)
    return {
        "ok": res.get("ok", False),
        "modo": "USB" if usar_usb else "Wi-Fi (SNMP)",
        "saida": res.get("stdout", ""),
        "erro": res.get("stderr") or res.get("erro", ""),
    }


def obter_catalogo_repositorios() -> dict[str, Any]:
    """Retorna a análise dos 8 repositórios clonados em vendor/ e perfis L4260 encontrados."""
    vendor_dir = BASE_DIR / "vendor"
    catalogo = [
        {
            "nome": "Ircama/epson_print_conf",
            "pasta": "vendor/epson_print_conf",
            "linguagem": "Python",
            "foco": "Protocolo proprietário Epson @BDC ST2, EEPROM, almofadas de tinta e suporte USB D4 + Wi-Fi SNMP",
            "integrado_como": "Motor principal de leitura profunda (@BDC), detecção USB, leitor/dump EEPROM, timer de desligamento e reset de almofadas com Dry-Run.",
        },
        {
            "nome": "Zedeldi/epson-printer-snmp",
            "pasta": "vendor/epson-printer-snmp",
            "linguagem": "Python",
            "foco": "OIDs privados Epson (1.3.6.1.4.1.1248.1.2.2.44.1.1.2.1) e diagnóstico SNMP dedicado",
            "integrado_como": "Mapeamento de OIDs corporativos Epson no coletor SNMP.",
        },
        {
            "nome": "lukasz-kurenda/printer-monitor",
            "pasta": "vendor/printer-monitor",
            "linguagem": "Python + SQLite",
            "foco": "Monitoramento contínuo em segundo plano, alertas e histórico persistente em banco SQLite",
            "integrado_como": "Banco SQLite (historico_impressora.db) e agendador automático em segundo plano configurável pela web.",
        },
        {
            "nome": "enzo-going/print-monitor-local",
            "pasta": "vendor/print-monitor-local",
            "linguagem": "Python + Flask + SQLite",
            "foco": "Análise de volume de páginas por período, contadores Epson e exportação CSV",
            "integrado_como": "Cálculo de delta de páginas no período, gráfico evolutivo SVG, OID 1.3.6.1.4.1.1248.1.2.2.27.1.1.5 e exportação CSV para Excel.",
        },
        {
            "nome": "Nexuist/Cartriage",
            "pasta": "vendor/Cartriage",
            "linguagem": "Python",
            "foco": "Auditoria multi-impressora na rede, prtMarkerPowerOnCount e relatório HTML",
            "integrado_como": "Leitura de páginas desde que ligada (prtMarkerPowerOnCount), auditoria de rede e exportação de relatórios.",
        },
        {
            "nome": "RxNaison/Epson-Waste-Reset",
            "pasta": "vendor/Epson-Waste-Reset",
            "linguagem": "C++ / Multiplataforma",
            "foco": "Banco de dados de modelos EcoTank (incluindo L4260) para manutenção de almofada via USB",
            "integrado_como": "Extração e exibição do perfil técnico oficial da L4260 direto do database.json clonado.",
        },
        {
            "nome": "agemilsonn/epson-l3250-l4260-reset",
            "pasta": "vendor/epson-l3250-l4260-reset",
            "linguagem": "C++ / CMake",
            "foco": "Implementação dedicada às linhas L3250 e L4260 com mapa de endereços",
            "integrado_como": "Referência cruzada do perfil L4260 em vendor/epson-l3250-l4260-reset/database.json.",
        },
        {
            "nome": "LeFZdev/reinkpy-fix",
            "pasta": "vendor/reinkpy-fix",
            "linguagem": "Python",
            "foco": "Tabela epson.toml de compatibilidade (mapeando L4260 = família ET-2850), D4 USB e netscan",
            "integrado_como": "Mapeamento de compatibilidade de família L4260/ET-2850 exibido no Laboratório Epson.",
        },
    ]

    for item in catalogo:
        item["clonado"] = (BASE_DIR / item["pasta"]).exists()

    perfil_l4260: dict[str, Any] = {}
    ewr_db = vendor_dir / "Epson-Waste-Reset" / "database.json"
    if ewr_db.exists():
        try:
            dados_ewr = json.loads(ewr_db.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(dados_ewr, dict):
                for chave, valor in dados_ewr.items():
                    if "L4260" in str(chave):
                        perfil_l4260["Epson-Waste-Reset"] = valor
                        break
        except Exception:
            pass

    l4260_db = vendor_dir / "epson-l3250-l4260-reset" / "database.json"
    if l4260_db.exists():
        try:
            dados_l = json.loads(l4260_db.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(dados_l, dict) and "L4260" in dados_l:
                perfil_l4260["epson-l3250-l4260-reset"] = dados_l["L4260"]
        except Exception:
            pass

    return {"repositorios": catalogo, "perfil_l4260": perfil_l4260}


# ---------------------------------------------------------------------------
# 3. Funções Básicas de Manutenção e Teste de Impressão (ESC/P2 RAW + IPP + Windows)
# ---------------------------------------------------------------------------

def _enviar_escp2_rede(ip: str, payload: bytes, titulo: str = "EpsonJob", timeout: float = 20.0) -> tuple[bool, str]:
    """Envia sequência ESC/P2 via LPR (porta 515, padrão Epson) com fallback para RAW TCP 9100."""
    # 1. Tenta LPR porta 515 (padrão oficial usado pelo epson_print_conf)
    try:
        with LprClient(ip, port="LPR", label=titulo, timeout=timeout) as client:
            client.send(payload)
        return True, f"{len(payload)} bytes enviados via LPR (porta 515) para {ip}."
    except Exception as exc_lpr:
        # 2. Fallback para RAW TCP 9100
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, 9100))
            sock.sendall(payload)
            return True, f"{len(payload)} bytes enviados via RAW (porta 9100) para {ip}."
        except OSError as exc_raw:
            return False, f"Falha LPR ({exc_lpr}) e RAW 9100 ({exc_raw})."
        finally:
            sock.close()


def _enviar_ipp_identify(ip: str) -> tuple[bool, str]:
    """Envia operação IPP Identify-Printer (0x003B) via IPPS porta 631."""
    uri = f"ipps://{ip}:631/ipp/print"
    buf = bytearray()
    buf.extend(struct.pack(">BBHI", 2, 0, 0x003B, 99))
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
    add_attr(0x45, "printer-uri", uri.encode("utf-8"))
    add_attr(0x44, "identify-actions", b"display")
    buf.append(0x03)

    try:
        resp = requests.post(
            f"https://{ip}:631/ipp/print",
            data=bytes(buf),
            headers={"Content-Type": "application/ipp"},
            timeout=5.0,
            verify=False,
        )
        if resp.status_code == 200 and len(resp.content) >= 4:
            status_code = struct.unpack(">H", resp.content[2:4])[0]
            return status_code == 0, f"Resposta IPP Identify-Printer: status 0x{status_code:04x}"
        return False, f"HTTP {resp.status_code} ao enviar Identify-Printer."
    except Exception as exc:
        return False, f"Erro IPP Identify-Printer: {exc}"


def executar_manutencao_basica(
    acao: str,
    ip: str,
    nome_impressora_windows: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Executa rotinas básicas de manutenção e teste de impressão:
    - verificacao_jatos: Padrão de verificação de jatos (ESC/P2 Remote NC).
    - limpeza_cabeca: Limpeza normal de cabeçote (todas as cores).
    - limpeza_profunda: Limpeza intensa / Power Clean (maior consumo de tinta).
    - teste_cores_escp2: Página de teste de cores CMYK (ESC/P2).
    - ejetar_papel: Envia Form Feed (0x0C) para ejetar folha na bandeja.
    - identificar_impressora: Comando IPP Identify-Printer (acende/sinaliza visor).
    - pagina_teste_windows: Envia página de teste oficial do Windows para a fila.
    """
    escp = EpsonEscp2()

    if acao == "pagina_teste_windows":
        alvo = nome_impressora_windows.strip()
        if not alvo:
            impr = listar_impressoras_windows()
            epson = next((p["nome"] for p in impr if "l4260" in p["nome"].lower() or "epson" in p["nome"].lower()), "")
            alvo = epson or (impr[0]["nome"] if impr else "")
        if not alvo:
            return {"ok": False, "mensagem": "Nenhuma impressora encontrada no Windows para enviar página de teste."}
        if dry_run:
            return {"ok": True, "mensagem": f"[DRY-RUN] Simularia envio da Página de Teste do Windows para '{alvo}'."}
        try:
            subprocess.Popen(["rundll32", "printui.dll,PrintUIEntry", "/k", "/n", alvo])
            return {"ok": True, "mensagem": f"Página de teste do Windows enviada para '{alvo}'!"}
        except Exception as exc:
            return {"ok": False, "mensagem": f"Erro ao disparar página de teste do Windows: {exc}"}

    if acao == "identificar_impressora":
        if dry_run:
            return {"ok": True, "mensagem": f"[DRY-RUN] Simularia sinal IPP Identify-Printer para {ip}:631."}
        ok, msg = _enviar_ipp_identify(ip)
        return {"ok": ok, "mensagem": msg}

    mapa_payloads = {
        "verificacao_jatos": ("Verificação de Jatos (Nozzle Check)", lambda: escp.check_nozzles(type=0)),
        "limpeza_cabeca": ("Limpeza Normal de Cabeçote", lambda: escp.clean_nozzles(group_index=0, power_clean=False)),
        "limpeza_profunda": ("Limpeza Profunda de Cabeçote (Power Clean)", lambda: escp.clean_nozzles(group_index=0, power_clean=True)),
        "teste_cores_escp2": ("Padrão de Teste de Cores CMYK (ESC/P2)", lambda: escp.test_color_pattern(get_pattern=True)),
        "ejetar_papel": ("Ejeção de Folha (Form Feed)", lambda: b"\x1b@\x0c"),
    }

    if acao not in mapa_payloads:
        return {"ok": False, "mensagem": f"Ação de manutenção desconhecida: {acao}"}

    titulo, gerador = mapa_payloads[acao]
    payload = gerador()
    if not isinstance(payload, (bytes, bytearray)):
        return {"ok": False, "mensagem": f"Não foi possível gerar o comando binário para '{titulo}'."}

    if dry_run:
        return {
            "ok": True,
            "mensagem": f"[DRY-RUN] Comando '{titulo}' gerado com sucesso ({len(payload)} bytes), mas não enviado à impressora.",
            "bytes_hex_preview": bytes(payload[:64]).hex(),
        }

    ok, detalhe = _enviar_escp2_rede(ip, bytes(payload), titulo=titulo)
    return {
        "ok": ok,
        "mensagem": f"{titulo}: {detalhe}",
    }


# ---------------------------------------------------------------------------
# 4. Integração com Painel Administrativo Avançado Epson (EWS /PRESENTATION/ADVANCED)
# ---------------------------------------------------------------------------

def _criar_sessao_ews(ip: str, senha: str) -> tuple[requests.Session | None, str]:
    """Autentica na interface administrativa oficial da Epson (/PRESENTATION/PSWD)."""
    if not senha:
        return None, "Informe a senha de administrador (padrão Epson: número de série da impressora)."
    sessao = requests.Session()
    sessao.headers.update({"User-Agent": "EpsonCentralPro/3.0"})
    try:
        resp = sessao.post(
            f"https://{ip}/PRESENTATION/PSWD",
            data={"session": senha, "from": "top", "trigger": "set", "access": ""},
            verify=False,
            timeout=6.0,
        )
        if "EPSON_COOKIE_SESSION" not in sessao.cookies.get_dict():
            return None, f"Falha na autenticação (HTTP {resp.status_code}). Verifique a senha de administrador."
        return sessao, ""
    except Exception as exc:
        return None, f"Erro ao conectar ao painel administrativo: {exc}"


def ler_painel_admin_ews(ip: str, senha: str) -> dict[str, Any]:
    """Lê definições de erro, energia, uso detalhado (P&B/Cor/Duplex), hardware e TCP/IP."""
    from bs4 import BeautifulSoup

    sessao, erro = _criar_sessao_ews(ip, senha)
    if not sessao:
        return {"ok": False, "mensagem": erro}

    resultado: dict[str, Any] = {"ok": True, "ip": ip}

    try:
        # 1. Definições de erro
        r_err = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/PRINTER_ERROR/TOP", verify=False, timeout=6.0)
        s_err = BeautifulSoup(r_err.text, "html.parser")
        err_map = {
            i.get("name"): i.get("value")
            for i in s_err.find_all("input", {"type": "radio"})
            if i.has_attr("checked")
        }
        resultado["definicoes_erro"] = {
            "aviso_tamanho_papel": err_map.get("INPUTR_PSIZE", "DONT") == "DO",
            "aviso_tipo_papel": err_map.get("INPUTR_PTYPE", "DONT") == "DO",
            "resolucao_automatica": err_map.get("INPUTR_AUTOERR", "DONT") == "DO",
        }

        # 2. Poupança de energia
        r_pwr = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/SYS_ENASAVE/TOP", verify=False, timeout=6.0)
        s_pwr = BeautifulSoup(r_pwr.text, "html.parser")
        sleep_inp = s_pwr.find("input", {"name": "INPUTT_SLEEPTIME"})
        off_sel = s_pwr.find("select", {"name": "INPUTD_AUTOOFFTIME"})
        off_val = "NONE"
        if off_sel:
            opt = off_sel.find("option", selected=True)
            if opt:
                off_val = opt.get("value", "NONE")
        resultado["energia"] = {
            "suspensao_min": int(sleep_inp.get("value", "15")) if sleep_inp and sleep_inp.get("value", "").isdigit() else 15,
            "auto_desligar": off_val,
        }

        # 3. Estado de utilização (1 face vs 2 faces, P&B vs Cor)
        r_uso = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/INFO_MENTINFO/TOP", verify=False, timeout=6.0)
        r_uso.encoding = "utf-8"
        s_uso = BeautifulSoup(r_uso.text, "html.parser")
        uso_linhas = []
        for tr in s_uso.find_all("tr"):
            cels = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"]) if c.get_text(strip=True)]
            if len(cels) == 5 and cels[1].isdigit():
                uso_linhas.append(
                    {
                        "formato": cels[0],
                        "uma_face_pb": int(cels[1]),
                        "uma_face_cor": int(cels[2]),
                        "duas_faces_pb": int(cels[3]),
                        "duas_faces_cor": int(cels[4]),
                    }
                )
        resultado["utilizacao"] = uso_linhas

        # 4. Estado do hardware (Scanner / Wi-Fi)
        r_hw = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/INFO_BEHAVIORINFO/TOP", verify=False, timeout=6.0)
        r_hw.encoding = "utf-8"
        s_hw = BeautifulSoup(r_hw.text, "html.parser")
        hw_linhas = [ln.strip() for ln in s_hw.get_text("\n", strip=True).splitlines() if ln.strip()]
        resultado["hardware"] = [ln for ln in hw_linhas if ln not in ("L4260 Series", "Atualizar")]

        # 5. Rede TCP/IP
        r_nw = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/NW_BASIC/TOP", verify=False, timeout=6.0)
        s_nw = BeautifulSoup(r_nw.text, "html.parser")
        nw_radios = {
            i.get("name"): i.get("value")
            for i in s_nw.find_all("input", {"type": "radio"})
            if i.has_attr("checked")
        }
        def _val(name: str) -> str:
            el = s_nw.find("input", {"name": name})
            return el.get("value", "") if el else ""

        resultado["rede_tcpip"] = {
            "modo_ip": nw_radios.get("INPUTR_TCPIPMETHOD", "AUTO"),
            "ip": _val("INPUTT_IP"),
            "mascara": _val("INPUTT_SUBNET"),
            "gateway": _val("INPUTT_DEFAULTGW"),
            "modo_dns": nw_radios.get("INPUTR_DNSMETHOD", "AUTO"),
            "dns_primario": _val("INPUTT_PDNS"),
            "dns_secundario": _val("INPUTT_SDNS"),
        }
        return resultado
    except Exception as exc:
        return {"ok": False, "mensagem": f"Erro ao ler páginas administrativas: {exc}"}


def salvar_painel_admin_ews(ip: str, senha: str, secao: str, valores: dict[str, Any]) -> dict[str, Any]:
    """Grava alterações diretamente nas páginas administrativas da Epson L4260."""
    from bs4 import BeautifulSoup

    sessao, erro = _criar_sessao_ews(ip, senha)
    if not sessao:
        return {"ok": False, "mensagem": erro}

    try:
        if secao == "definicoes_erro":
            r = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/PRINTER_ERROR/TOP", verify=False, timeout=6.0)
            tok = BeautifulSoup(r.text, "html.parser").find("input", {"name": "INPUTT_SETUPTOKEN"})["value"]
            resp = sessao.post(
                f"https://{ip}/PRESENTATION/ADVANCED/PRINTER_ERROR/SET",
                data={
                    "INPUTR_PSIZE": "DO" if valores.get("aviso_tamanho_papel") else "DONT",
                    "INPUTR_PTYPE": "DO" if valores.get("aviso_tipo_papel") else "DONT",
                    "INPUTR_AUTOERR": "DO" if valores.get("resolucao_automatica") else "DONT",
                    "INPUTT_SETUPTOKEN": tok,
                },
                verify=False,
                timeout=6.0,
            )
            return {"ok": resp.status_code == 200, "mensagem": "Definições de erro salvas diretamente na impressora!"}

        if secao == "energia":
            r = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/SYS_ENASAVE/TOP", verify=False, timeout=6.0)
            tok = BeautifulSoup(r.text, "html.parser").find("input", {"name": "INPUTT_SETUPTOKEN"})["value"]
            sleep_min = max(1, min(60, int(valores.get("suspensao_min", 60))))
            auto_off = str(valores.get("auto_desligar", "NONE"))
            if auto_off not in {"NONE", "TIME30", "TIME60", "TIME120", "TIME240", "TIME480", "TIME720"}:
                auto_off = "NONE"
            resp = sessao.post(
                f"https://{ip}/PRESENTATION/ADVANCED/SYS_ENASAVE/SET",
                data={
                    "INPUTT_SLEEPTIME": str(sleep_min),
                    "INPUTD_AUTOOFFTIME": auto_off,
                    "INPUTT_SETUPTOKEN": tok,
                },
                verify=False,
                timeout=6.0,
            )
            return {"ok": resp.status_code == 200, "mensagem": f"Energia salva na impressora (suspensão: {sleep_min} min, desligar: {auto_off})!"}

        if secao == "rede_tcpip":
            r = sessao.get(f"https://{ip}/PRESENTATION/ADVANCED/NW_BASIC/TOP", verify=False, timeout=6.0)
            soup = BeautifulSoup(r.text, "html.parser")
            form = soup.find("form")
            data = {}
            for inp in form.find_all("input"):
                name = inp.get("name")
                if not name:
                    continue
                t = (inp.get("type") or "text").lower()
                if t == "radio":
                    if inp.has_attr("checked"):
                        data[name] = inp.get("value", "")
                elif t == "checkbox":
                    if inp.has_attr("checked"):
                        data[name] = inp.get("value", "on")
                elif t not in ("submit", "button", "reset"):
                    data[name] = inp.get("value", "")

            data["INPUTR_TCPIPMETHOD"] = "MANUAL" if valores.get("modo_ip") == "MANUAL" else "AUTO"
            if valores.get("ip"):
                data["INPUTT_IP"] = str(valores["ip"]).strip()
            if valores.get("mascara"):
                data["INPUTT_SUBNET"] = str(valores["mascara"]).strip()
            if valores.get("gateway"):
                data["INPUTT_DEFAULTGW"] = str(valores["gateway"]).strip()
            data["INPUTR_DNSMETHOD"] = "MANUAL" if valores.get("modo_dns") == "MANUAL" else "AUTO"
            if valores.get("dns_primario"):
                data["INPUTT_PDNS"] = str(valores["dns_primario"]).strip()
            if valores.get("dns_secundario"):
                data["INPUTT_SDNS"] = str(valores["dns_secundario"]).strip()

            r_conf = sessao.post(f"https://{ip}/PRESENTATION/ADVANCED/NW_BASIC/CONFIRM", data=data, verify=False, timeout=8.0)
            soup2 = BeautifulSoup(r_conf.text, "html.parser")
            form2 = soup2.find("form")
            if not form2:
                return {"ok": False, "mensagem": "A impressora não retornou a tela de confirmação de rede."}
            data2 = {
                inp.get("name"): inp.get("value", "")
                for inp in form2.find_all("input")
                if inp.get("name") and (inp.get("type") or "").lower() not in ("submit", "button", "reset")
            }
            next_url = f"https://{ip}/PRESENTATION/ADVANCED/NW_BASIC/" + form2.get("action")
            r_set = sessao.post(next_url, data=data2, verify=False, timeout=10.0)
            return {
                "ok": r_set.status_code == 200,
                "mensagem": "Configurações de rede TCP/IP gravadas! Aguarde ~6 segundos enquanto a impressora reinicia a interface Wi-Fi.",
            }

        return {"ok": False, "mensagem": f"Seção administrativa desconhecida: {secao}"}
    except Exception as exc:
        return {"ok": False, "mensagem": f"Erro ao gravar na impressora: {exc}"}
