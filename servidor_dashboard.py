"""
Servidor Web local (ThreadingHTTPServer) para a Central Unificada de Diagnóstico & Controle Epson.

Reúne em uma única API REST:
- Coleta completa (Ping, Portas, TLS, Web EWS, SNMP + OIDs Epson, IPP/IPPS, @BDC).
- Histórico persistente em SQLite + monitoramento automático em segundo plano + exportação CSV/Markdown.
- Escrita no Windows (alterar papel, duplex, cor, limpar fila).
- Manutenção Epson via Wi-Fi ou Cabo USB (epson_print_conf: @BDC, EEPROM, timer, reset almofadas).
- Catálogo e perfis L4260 extraídos dos 8 repositórios clonados em vendor/.
"""

import json
import pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from analisador import analisar_diagnostico, gerar_markdown
from coletor_rede import coletar_tudo
from controlador_impressora import (
    alterar_config_windows,
    executar_acao_epson,
    executar_manutencao_basica,
    ler_eeprom_epson,
    ler_epson_proprietario,
    ler_painel_admin_ews,
    limpar_fila_windows,
    listar_dispositivos_usb,
    listar_impressoras_windows,
    obter_catalogo_repositorios,
    salvar_painel_admin_ews,
)
from historico_db import (
    MonitorBackground,
    exportar_historico_csv,
    inicializar_banco,
    listar_historico,
    registrar_coleta,
)
from scanner_rede import descobrir_impressoras


STATIC_DIR = pathlib.Path(__file__).resolve().parent / "static"
MONITOR_BG = MonitorBackground()


def _sanitizar_json(obj: Any) -> Any:
    """Converte bytes/tuplas/objetos não-JSON em representações serializáveis."""
    if isinstance(obj, bytes):
        return obj.hex()
    if isinstance(obj, dict):
        return {str(k): _sanitizar_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_sanitizar_json(x) for x in obj]
    return obj


def executar_e_registrar(ip: str) -> dict[str, Any]:
    """Executa coleta completa + análise + @BDC e grava no banco SQLite."""
    dados = coletar_tudo(ip)
    relatorio = analisar_diagnostico(dados)
    relatorio["epson_proprietario"] = ler_epson_proprietario(ip=ip, usar_usb=False)
    try:
        registrar_coleta(relatorio)
    except Exception as exc:
        relatorio["aviso_db"] = str(exc)
    return relatorio


class DashboardHandler(BaseHTTPRequestHandler):
    """Handler HTTP para o dashboard web unificado e endpoints da API local."""

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[WEB] {self.address_string()} - {format % args}")

    def _enviar_json(self, dados: Any, status: int = 200) -> None:
        corpo = json.dumps(_sanitizar_json(dados), ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def _ler_corpo_json(self) -> dict[str, Any]:
        tamanho = int(self.headers.get("Content-Length", "0") or 0)
        if tamanho <= 0:
            return {}
        bruto = self.rfile.read(tamanho).decode("utf-8", errors="replace")
        return json.loads(bruto) if bruto else {}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        caminho = parsed.path
        qs = parse_qs(parsed.query)

        if caminho in ("/", "/index.html"):
            arquivo = STATIC_DIR / "dashboard.html"
            if not arquivo.exists():
                self.send_error(404, "dashboard.html não encontrado")
                return
            conteudo = arquivo.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(conteudo)))
            self.end_headers()
            self.wfile.write(conteudo)
            return

        if caminho == "/api/descobrir":
            self._enviar_json({"impressoras": descobrir_impressoras()})
            return

        if caminho == "/api/diagnostico":
            ip = (qs.get("ip") or [""])[0].strip()
            if not ip:
                self._enviar_json({"erro": "Informe o endereço IP da impressora."}, status=400)
                return
            self._enviar_json(executar_e_registrar(ip))
            return

        if caminho == "/api/historico":
            self._enviar_json(listar_historico(limite=100))
            return

        if caminho == "/api/historico/csv":
            csv_bytes = exportar_historico_csv().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="historico_impressora.csv"')
            self.send_header("Content-Length", str(len(csv_bytes)))
            self.end_headers()
            self.wfile.write(csv_bytes)
            return

        if caminho == "/api/monitor":
            self._enviar_json(MONITOR_BG.estado())
            return

        if caminho == "/api/repositorios":
            self._enviar_json(obter_catalogo_repositorios())
            return

        if caminho == "/api/exportar-md":
            ip = (qs.get("ip") or [""])[0].strip()
            if not ip:
                self._enviar_json({"erro": "Informe o endereço IP da impressora."}, status=400)
                return
            relatorio = executar_e_registrar(ip)
            md = gerar_markdown(relatorio).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="diagnostico_{ip}.md"')
            self.send_header("Content-Length", str(len(md)))
            self.end_headers()
            self.wfile.write(md)
            return

        if caminho == "/api/windows/impressoras":
            self._enviar_json({"impressoras": listar_impressoras_windows()})
            return

        if caminho == "/api/epson/usb":
            self._enviar_json(listar_dispositivos_usb())
            return

        if caminho == "/api/epson/ler":
            ip = (qs.get("ip") or [""])[0].strip()
            usar_usb = (qs.get("usb") or ["false"])[0].lower() == "true"
            modelo = (qs.get("modelo") or ["L4160"])[0].strip()
            self._enviar_json(ler_epson_proprietario(ip=ip or None, usar_usb=usar_usb, modelo=modelo))
            return

        self.send_error(404, "Endpoint não encontrado")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        caminho = parsed.path
        try:
            body = self._ler_corpo_json()
        except Exception as exc:
            self._enviar_json({"ok": False, "mensagem": f"JSON inválido: {exc}"}, status=400)
            return

        if caminho == "/api/monitor":
            estado = MONITOR_BG.configurar(
                ativo=bool(body.get("ativo", False)),
                ip=str(body.get("ip", "")),
                intervalo_min=int(body.get("intervalo_min", 15)),
                callback_coleta=lambda ip_alvo: executar_e_registrar(ip_alvo),
            )
            self._enviar_json(estado)
            return

        if caminho == "/api/windows/configurar":
            res = alterar_config_windows(
                nome_impressora=body.get("nome_impressora", ""),
                tamanho_papel=body.get("tamanho_papel"),
                duplex=body.get("duplex"),
                cor=body.get("cor"),
            )
            self._enviar_json(res)
            return

        if caminho == "/api/windows/limpar-fila":
            res = limpar_fila_windows(body.get("nome_impressora", ""))
            self._enviar_json(res)
            return

        if caminho == "/api/epson/acao":
            res = executar_acao_epson(
                acao=body.get("acao", ""),
                ip=body.get("ip"),
                usar_usb=bool(body.get("usar_usb", False)),
                modelo=body.get("modelo", "L4160"),
                dry_run=bool(body.get("dry_run", True)),
                valor_minutos=body.get("valor_minutos"),
            )
            self._enviar_json(res)
            return

        if caminho == "/api/epson/eeprom":
            res = ler_eeprom_epson(
                enderecos=str(body.get("enderecos", "")),
                faixa_inicio=str(body.get("faixa_inicio", "")),
                faixa_fim=str(body.get("faixa_fim", "")),
                ip=body.get("ip"),
                usar_usb=bool(body.get("usar_usb", False)),
                modelo=body.get("modelo", "L4160"),
            )
            self._enviar_json(res)
            return

        if caminho == "/api/manutencao":
            res = executar_manutencao_basica(
                acao=str(body.get("acao", "")),
                ip=str(body.get("ip", "")),
                nome_impressora_windows=str(body.get("nome_impressora_windows", "")),
                dry_run=bool(body.get("dry_run", False)),
            )
            self._enviar_json(res)
            return

        if caminho == "/api/ews/ler":
            res = ler_painel_admin_ews(
                ip=str(body.get("ip", "")),
                senha=str(body.get("senha", "")),
            )
            self._enviar_json(res)
            return

        if caminho == "/api/ews/salvar":
            res = salvar_painel_admin_ews(
                ip=str(body.get("ip", "")),
                senha=str(body.get("senha", "")),
                secao=str(body.get("secao", "")),
                valores=body.get("valores") or {},
            )
            self._enviar_json(res)
            return

        self.send_error(404, "Endpoint POST não encontrado")


def iniciar_servidor(host: str = "127.0.0.1", porta: int = 8765) -> None:
    """Inicia o servidor HTTP local do dashboard unificado."""
    inicializar_banco()
    server = ThreadingHTTPServer((host, porta), DashboardHandler)
    print(f"Central Unificada Epson rodando em: http://{host}:{porta}")
    print("Pressione Ctrl+C para encerrar.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
    finally:
        server.server_close()
