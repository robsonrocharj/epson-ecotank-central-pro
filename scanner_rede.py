"""
Módulo de descoberta automática de impressoras na rede local.

Identifica sub-redes IPv4 locais ativas (ignorando interfaces virtuais/loopback
quando possível, mas permitindo varredura customizada) e localiza dispositivos
com portas de impressão abertas (631, 9100, 80, 443).
"""

import concurrent.futures
import ipaddress
import socket
import subprocess
import re
from typing import Any

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def listar_subredes_locais() -> list[str]:
    """Obtém as sub-redes /24 ativas da máquina local via ipconfig."""
    subredes: list[str] = []
    try:
        proc = subprocess.run(["ipconfig"], capture_output=True, timeout=5)
        texto = proc.stdout.decode("cp850", errors="replace")
        # Captura endereços IPv4 válidos
        ips = re.findall(r"IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", texto)
        for ip in ips:
            if ip.startswith("127.") or ip.startswith("169.254."):
                continue
            rede = str(ipaddress.IPv4Network(f"{ip}/24", strict=False))
            if rede not in subredes:
                subredes.append(rede)
    except Exception:
        pass
    return subredes


def _inspecionar_host(ip: str) -> dict[str, Any] | None:
    """Verifica portas de impressora em um IP e tenta identificar o modelo."""
    portas_abertas: list[int] = []
    for porta in (631, 9100, 80, 443):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.35)
        try:
            if sock.connect_ex((ip, porta)) == 0:
                portas_abertas.append(porta)
        except OSError:
            pass
        finally:
            sock.close()

    # Filtra apenas dispositivos com perfil de impressora (631 ou 9100 abertas)
    if 631 not in portas_abertas and 9100 not in portas_abertas:
        return None

    modelo = "Impressora de Rede Desconhecida"
    fabricante = "Desconhecido"

    # Tenta identificar rapidamente via HTTPS/HTTP Web Epson
    for esquema in ("https", "http"):
        if (esquema == "https" and 443 not in portas_abertas) and (esquema == "http" and 80 not in portas_abertas):
            continue
        try:
            resp = requests.get(
                f"{esquema}://{ip}/PRESENTATION/HTML/TOP/PRTINFO.HTML",
                timeout=1.5,
                verify=False,
            )
            if resp.status_code == 200:
                m = re.search(r"<title>(.*?)</title>", resp.text, re.IGNORECASE | re.DOTALL)
                if m and m.group(1).strip():
                    modelo = m.group(1).strip()
                if "epson" in resp.text.lower() or "l4260" in modelo.lower():
                    fabricante = "Epson"
                break
        except Exception:
            pass

    return {
        "ip": ip,
        "modelo": modelo,
        "fabricante": fabricante,
        "portas_abertas": portas_abertas,
    }


def descobrir_impressoras(subredes: list[str] | None = None, max_workers: int = 100) -> list[dict[str, Any]]:
    """
    Varre as sub-redes locais em busca de impressoras.

    Se `subredes` não for informado, detecta automaticamente as redes locais.
    """
    alvos_redes = subredes or listar_subredes_locais()
    todos_ips: list[str] = []
    for rede_str in alvos_redes:
        try:
            rede = ipaddress.IPv4Network(rede_str, strict=False)
            todos_ips.extend(str(ip) for ip in rede.hosts())
        except ValueError:
            continue

    encontradas: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        for resultado in ex.map(_inspecionar_host, todos_ips):
            if resultado:
                encontradas.append(resultado)

    # Ordena priorizando Epson e porta 631 aberta
    encontradas.sort(key=lambda x: (x["fabricante"] != "Epson", 631 not in x["portas_abertas"], x["ip"]))
    return encontradas
