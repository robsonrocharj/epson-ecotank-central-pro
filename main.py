"""
Ponto de entrada principal da Central de Diagnóstico & Controle Epson L4260.

Exemplos de uso:
  python main.py                     -> Inicia o Dashboard Web local (http://127.0.0.1:8765)
  python main.py --porta 9000        -> Inicia o Dashboard Web em outra porta
  python main.py --cli --ip 192.168.1.50   -> Executa diagnóstico completo no terminal
  python main.py --cli --auto        -> Descobre o IP automaticamente e imprime relatório
"""

import argparse
import pathlib

from analisador import analisar_diagnostico, gerar_markdown
from coletor_rede import coletar_tudo
from scanner_rede import descobrir_impressoras
from servidor_dashboard import iniciar_servidor


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Central de Diagnóstico & Controle para Impressoras Epson (Rede + USB + Windows)"
    )
    parser.add_argument("--cli", action="store_true", help="Executa apenas no terminal sem abrir servidor web")
    parser.add_argument("--ip", default="", help="Endereço IP da impressora (use --auto para descobrir na rede)")
    parser.add_argument("--auto", action="store_true", help="Descobre automaticamente a impressora na rede local")
    parser.add_argument("--porta", type=int, default=8765, help="Porta HTTP do Dashboard Web local")
    parser.add_argument("--exportar", help="Salva o relatório Markdown no caminho especificado (modo --cli)")
    args = parser.parse_args()

    if args.cli:
        ip = args.ip
        if args.auto or not ip:
            print("Buscando impressoras na rede local...")
            encontradas = descobrir_impressoras()
            if not encontradas:
                print("Nenhuma impressora encontrada na rede local.")
                return
            ip = encontradas[0]["ip"]
            print(f"Impressora selecionada automaticamente: {ip} ({encontradas[0]['modelo']})")

        print(f"Coletando diagnóstico completo de {ip}...")
        dados = coletar_tudo(ip)
        relatorio = analisar_diagnostico(dados)
        md = gerar_markdown(relatorio)
        print("\n" + md)
        if args.exportar:
            pathlib.Path(args.exportar).write_text(md, encoding="utf-8")
            print(f"Relatório salvo em: {args.exportar}")
    else:
        iniciar_servidor(host="127.0.0.1", porta=args.porta)


if __name__ == "__main__":
    main()
