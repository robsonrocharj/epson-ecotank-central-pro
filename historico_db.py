"""
Banco de dados SQLite local para histórico de diagnósticos, páginas e tintas.

Inspirado em `lukasz-kurenda/printer-monitor` e `enzo-going/print-monitor-local`:
- Persiste automaticamente cada diagnóstico executado.
- Calcula consumo de páginas entre coletas e estatísticas históricas.
- Exporta o histórico completo em CSV (UTF-8 com BOM para abrir direto no Excel).
- Fornece um agendador leve em segundo plano para monitoramento contínuo opcional.
"""

import csv
import io
import pathlib
import sqlite3
import threading
import time
from typing import Any, Callable


DB_PATH = pathlib.Path(__file__).resolve().parent / "historico_impressora.db"


def inicializar_banco() -> None:
    """Cria as tabelas SQLite caso ainda não existam."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS coletas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                ip TEXT NOT NULL,
                modelo TEXT,
                serial TEXT,
                firmware TEXT,
                saude_geral TEXT,
                total_paginas INTEGER,
                paginas_desde_ligada INTEGER,
                tinta_bk INTEGER,
                tinta_c INTEGER,
                tinta_m INTEGER,
                tinta_y INTEGER,
                papel_snmp TEXT,
                papel_ipp TEXT,
                almofada_1 TEXT,
                almofada_2 TEXT,
                ping_ms INTEGER
            )
            """
        )
        conn.commit()


def registrar_coleta(relatorio: dict[str, Any]) -> None:
    """Grava um registro resumido da coleta atual no SQLite."""
    inicializar_banco()
    r = relatorio.get("resumo", {})
    p = relatorio.get("papel", {})
    c = relatorio.get("conectividade", {})
    bdc = (relatorio.get("epson_proprietario") or {}).get("dados") or {}
    bdc_status = bdc.get("printer_status") or {}

    tintas_map = {}
    for t in relatorio.get("tintas", []):
        nome = str(t.get("nome", "")).lower()
        if "preto" in nome or "black" in nome:
            tintas_map["bk"] = t.get("nivel_pct")
        elif "ciano" in nome or "cyan" in nome:
            tintas_map["c"] = t.get("nivel_pct")
        elif "magenta" in nome:
            tintas_map["m"] = t.get("nivel_pct")
        elif "amarelo" in nome or "yellow" in nome:
            tintas_map["y"] = t.get("nivel_pct")

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO coletas (
                timestamp, ip, modelo, serial, firmware, saude_geral,
                total_paginas, paginas_desde_ligada,
                tinta_bk, tinta_c, tinta_m, tinta_y,
                papel_snmp, papel_ipp, almofada_1, almofada_2, ping_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                relatorio.get("timestamp"),
                relatorio.get("ip"),
                r.get("modelo"),
                r.get("serial"),
                r.get("firmware"),
                relatorio.get("saude_geral"),
                r.get("total_paginas"),
                r.get("paginas_desde_ligada"),
                tintas_map.get("bk"),
                tintas_map.get("c"),
                tintas_map.get("m"),
                tintas_map.get("y"),
                p.get("snmp_formato_detectado"),
                p.get("ipp_media_default"),
                str(bdc_status.get("maintenance_box_1", "")),
                str(bdc_status.get("maintenance_box_2", "")),
                (c.get("ping") or {}).get("media_ms"),
            ),
        )
        conn.commit()


def listar_historico(limite: int = 100) -> dict[str, Any]:
    """Retorna as últimas coletas e estatísticas de consumo."""
    inicializar_banco()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM coletas ORDER BY id DESC LIMIT ?", (limite,)
        ).fetchall()

    registros = [dict(row) for row in rows]
    cronologico = list(reversed(registros))

    paginas_validas = [r["total_paginas"] for r in cronologico if isinstance(r.get("total_paginas"), int)]
    delta_paginas = (paginas_validas[-1] - paginas_validas[0]) if len(paginas_validas) >= 2 else 0

    return {
        "total_registros": len(registros),
        "paginas_atual": paginas_validas[-1] if paginas_validas else None,
        "paginas_inicial": paginas_validas[0] if paginas_validas else None,
        "delta_paginas_periodo": max(0, delta_paginas),
        "registros": registros,
        "serie_cronologica": cronologico,
    }


def exportar_historico_csv() -> str:
    """Exporta todo o histórico em CSV (com BOM UTF-8 para Excel em pt-BR)."""
    inicializar_banco()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM coletas ORDER BY id DESC").fetchall()

    buf = io.StringIO()
    buf.write("\ufeff")  # BOM UTF-8
    colunas = [
        "id", "timestamp", "ip", "modelo", "serial", "firmware", "saude_geral",
        "total_paginas", "paginas_desde_ligada", "tinta_bk", "tinta_c",
        "tinta_m", "tinta_y", "papel_snmp", "papel_ipp", "almofada_1",
        "almofada_2", "ping_ms",
    ]
    writer = csv.DictWriter(buf, fieldnames=colunas, delimiter=";")
    writer.writeheader()
    for row in rows:
        writer.writerow(dict(row))
    return buf.getvalue()


class MonitorBackground:
    """Monitor periódico leve em segundo plano (estilo printer-monitor)."""

    def __init__(self) -> None:
        self._ativo = False
        self._intervalo_min = 15
        self._ip = ""
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._ultimo_erro: str | None = None

    def estado(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ativo": self._ativo,
                "intervalo_min": self._intervalo_min,
                "ip": self._ip,
                "ultimo_erro": self._ultimo_erro,
            }

    def configurar(
        self,
        ativo: bool,
        ip: str,
        intervalo_min: int,
        callback_coleta: Callable[[str], None],
    ) -> dict[str, Any]:
        with self._lock:
            self._ativo = ativo
            self._ip = ip or self._ip
            self._intervalo_min = max(1, min(1440, int(intervalo_min or 15)))
            self._ultimo_erro = None

            if self._ativo and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(
                    target=self._loop, args=(callback_coleta,), daemon=True
                )
                self._thread.start()
        return self.estado()

    def _loop(self, callback_coleta: Callable[[str], None]) -> None:
        while True:
            with self._lock:
                if not self._ativo:
                    return
                ip = self._ip
                intervalo_seg = self._intervalo_min * 60

            try:
                callback_coleta(ip)
                with self._lock:
                    self._ultimo_erro = None
            except Exception as exc:
                with self._lock:
                    self._ultimo_erro = str(exc)

            # Dorme em fatias de 2s para responder rápido ao desligamento
            restante = intervalo_seg
            while restante > 0:
                time.sleep(min(2, restante))
                restante -= 2
                with self._lock:
                    if not self._ativo:
                        return
