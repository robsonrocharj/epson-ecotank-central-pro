"""
Motor de análise e diagnóstico inteligente para impressoras de rede (foco Epson EcoTank).

Recebe o dicionário bruto produzido por `coletor_rede.coletar_tudo` e produz:
- Resumo executivo (modelo, firmware, serial, uptime formatado, total de páginas, saúde geral).
- Níveis de tinta normalizados (CMYK) com indicação de alerta.
- Análise detalhada de tamanho de papel (SNMP em mm vs. IPP media-default/media-ready).
- Lista priorizada de achados, causas prováveis e ações recomendadas em pt-BR.
- Exportação para relatório Markdown objetivo.
"""

from typing import Any


# Tabela de tamanhos de papel conhecidos em milímetros (largura x altura)
TAMANHOS_PAPEL_MM = [
    ("A4 (210 × 297 mm)", 210.0, 297.0),
    ("Carta / Letter (215,9 × 279,4 mm)", 215.9, 279.4),
    ("Ofício / Legal (215,9 × 355,6 mm)", 215.9, 355.6),
    ("A6 (105 × 148 mm)", 105.0, 148.0),
    ("10 × 15 cm / 4×6 pol", 101.6, 152.4),
    ("13 × 18 cm / 5×7 pol", 127.0, 177.8),
]

ESTADOS_PRINTER_MIB = {
    "1": "Outro",
    "2": "Desconhecido",
    "3": "Ociosa (Pronta)",
    "4": "Imprimindo",
    "5": "Aquecendo",
}

ESTADOS_IPP = {
    3: "Ociosa (Pronta)",
    4: "Processando / Imprimindo",
    5: "Parada (Erro/Pausa)",
}


def formatar_uptime(segundos: int | None) -> str:
    """Converte segundos em formato legível (ex: 1d 2h 15m)."""
    if segundos is None or segundos < 0:
        return "Indisponível"
    dias, resto = divmod(int(segundos), 86400)
    horas, resto = divmod(resto, 3600)
    minutos, segs = divmod(resto, 60)
    partes = []
    if dias:
        partes.append(f"{dias}d")
    if horas:
        partes.append(f"{horas}h")
    if minutos:
        partes.append(f"{minutos}m")
    partes.append(f"{segs}s")
    return " ".join(partes)


def identificar_papel_por_mm(largura_mm: float | None, altura_mm: float | None) -> str:
    """Identifica o nome comercial do papel com base nas dimensões em mm (tolerância 2 mm)."""
    if largura_mm is None or altura_mm is None:
        return "Desconhecido"
    for nome, w, h in TAMANHOS_PAPEL_MM:
        if (abs(largura_mm - w) <= 2.5 and abs(altura_mm - h) <= 2.5) or (
            abs(largura_mm - h) <= 2.5 and abs(altura_mm - w) <= 2.5
        ):
            return nome
    return f"Personalizado ({largura_mm:.1f} × {altura_mm:.1f} mm)"


def _primeiro_valor_tabela(tabelas: dict[str, list[dict[str, str]]], chave: str) -> str | None:
    linhas = tabelas.get(chave, [])
    if not linhas:
        return None
    return linhas[0].get("valor")


def analisar_diagnostico(dados: dict[str, Any]) -> dict[str, Any]:
    """Analisa os dados coletados e retorna relatório estruturado."""
    conect = dados.get("conectividade", {})
    web = dados.get("web", {})
    snmp = dados.get("snmp", {})
    ipp = dados.get("ipp", {})

    esc = snmp.get("escalares", {}) if snmp.get("respondendo") else {}
    tabs = snmp.get("tabelas", {}) if snmp.get("respondendo") else {}
    ipp_attrs = ipp.get("atributos", {}) if ipp.get("ok") else {}

    # 1. Identificação e resumo
    modelo = (
        (ipp_attrs.get("printer-make-and-model") or [None])[0]
        or esc.get("hrDeviceDescr")
        or esc.get("prtGeneralPrinterName")
        or "Impressora de Rede"
    )
    firmware = (
        (ipp_attrs.get("printer-firmware-string-version") or [None])[0]
        or web.get("firmware_web")
        or "Indisponível"
    )
    serial = esc.get("prtGeneralSerialNumber") or "Indisponível"
    hostname = esc.get("sysName") or web.get("rede_wifi", {}).get("Nome do disposit.") or "Indisponível"

    total_paginas_str = _primeiro_valor_tabela(tabs, "prtMarkerLifeCount")
    total_paginas = int(total_paginas_str) if total_paginas_str and total_paginas_str.isdigit() else None

    paginas_ligada_str = _primeiro_valor_tabela(tabs, "prtMarkerPowerOnCount")
    paginas_desde_ligada = int(paginas_ligada_str) if paginas_ligada_str and paginas_ligada_str.isdigit() else None

    uptime_seg = (ipp_attrs.get("printer-up-time") or [None])[0]
    if uptime_seg is None and isinstance(esc.get("sysUpTime"), int):
        uptime_seg = esc.get("sysUpTime")

    visor_linhas = [r["valor"] for r in tabs.get("prtConsoleDisplayBufferText", []) if r.get("valor")]
    visor_texto = " / ".join(visor_linhas) if visor_linhas else "Indisponível"

    estado_snmp_cod = str(esc.get("hrPrinterStatus") or "")
    estado_snmp = ESTADOS_PRINTER_MIB.get(estado_snmp_cod, "Desconhecido")
    estado_ipp_cod = (ipp_attrs.get("printer-state") or [None])[0]
    estado_ipp = ESTADOS_IPP.get(estado_ipp_cod, "Desconhecido")

    # 2. Níveis de tinta (prioriza IPP CMYK, com fallback SNMP)
    tintas: list[dict[str, Any]] = []
    nomes_tinta = ipp_attrs.get("marker-names", [])
    niveis_tinta = ipp_attrs.get("marker-levels", [])
    cores_tinta = ipp_attrs.get("marker-colors", [])
    limites_baixos = ipp_attrs.get("marker-low-levels", [])

    traducao_cores = {
        "Black ink": "Preto (BK)",
        "Cyan ink": "Ciano (C)",
        "Magenta ink": "Magenta (M)",
        "Yellow ink": "Amarelo (Y)",
    }

    for i, nome in enumerate(nomes_tinta):
        nivel = niveis_tinta[i] if i < len(niveis_tinta) else None
        cor_hex = cores_tinta[i] if i < len(cores_tinta) else "#64748b"
        limite = limites_baixos[i] if i < len(limites_baixos) else 15
        baixo = isinstance(nivel, int) and isinstance(limite, int) and nivel <= limite
        tintas.append(
            {
                "nome": traducao_cores.get(str(nome), str(nome)),
                "nivel_pct": nivel,
                "limite_baixo_pct": limite,
                "cor_hex": cor_hex,
                "baixo": baixo,
            }
        )

    # 3. Análise de Papel (SNMP vs IPP)
    dim_unit = _primeiro_valor_tabela(tabs, "prtInputDimUnit")
    feed_decl = _primeiro_valor_tabela(tabs, "prtInputMediaDimFeedDirDeclared")
    xfeed_decl = _primeiro_valor_tabela(tabs, "prtInputMediaDimXFeedDirDeclared")
    bandeja_nome = _primeiro_valor_tabela(tabs, "prtInputName") or "Bandeja Padrão"

    largura_mm = None
    altura_mm = None
    if feed_decl and xfeed_decl and feed_decl.isdigit() and xfeed_decl.isdigit():
        fator = 1000.0 if dim_unit == "4" else (10000.0 / 25.4 if dim_unit == "3" else 1000.0)
        altura_mm = round(int(feed_decl) / fator, 1)
        largura_mm = round(int(xfeed_decl) / fator, 1)

    papel_snmp_nome = identificar_papel_por_mm(largura_mm, altura_mm)
    media_default = (ipp_attrs.get("media-default") or [None])[0]
    media_ready = ipp_attrs.get("media-ready", [])
    media_supported = ipp_attrs.get("media-supported", [])

    eh_carta_snmp = "Carta" in papel_snmp_nome
    eh_a4_snmp = "A4" in papel_snmp_nome
    eh_carta_ipp = media_default == "na_letter_8.5x11in"
    eh_a4_ipp = media_default == "iso_a4_210x297mm"

    papel_info = {
        "bandeja": bandeja_nome,
        "snmp_largura_mm": largura_mm,
        "snmp_altura_mm": altura_mm,
        "snmp_formato_detectado": papel_snmp_nome,
        "ipp_media_default": media_default,
        "ipp_media_ready": media_ready,
        "suporta_a4": "iso_a4_210x297mm" in media_supported,
        "suporta_carta": "na_letter_8.5x11in" in media_supported,
        "media_supported": media_supported,
        "duplex_suportado": any("two-sided" in str(s) for s in ipp_attrs.get("sides-supported", [])),
        "sides_default": (ipp_attrs.get("sides-default") or [None])[0],
        "color_suportado": bool((ipp_attrs.get("color-supported") or [False])[0]),
    }

    # 4. Alertas brutos e Motor de Diagnóstico Inteligente
    bits_erro_snmp = (esc.get("hrPrinterDetectedErrorState") or {}).get("bits_ativos", [])
    alertas_snmp = [r["valor"] for r in tabs.get("prtAlertDescription", []) if r.get("valor")]
    ipp_reasons = [str(r) for r in ipp_attrs.get("printer-state-reasons", []) if r and r != "none"]

    achados: list[dict[str, str]] = []

    # Regra 1: Papel configurado como Carta em vez de A4
    if eh_carta_snmp:
        achados.append(
            {
                "severidade": "critico",
                "titulo": "Tamanho de papel travado em CARTA (Letter) na memória da bandeja",
                "detalhe": (
                    f"SNMP reporta {largura_mm} × {altura_mm} mm ({papel_snmp_nome}) e "
                    f"IPP media-default = '{media_default}'. No Brasil, o padrão é A4 (210 × 297 mm)."
                ),
                "causa": "Configuração divergente salva na memória da bandeja da impressora (não é defeito físico de sensor).",
                "acao": (
                    "No visor LCD da impressora: Configurações → Configuração do Papel → Tamanho do Papel → A4. "
                    "Para evitar novos travamentos, desative também o 'Aviso de Erro de Configuração de Papel'."
                ),
            }
        )
    elif eh_a4_snmp and eh_carta_ipp:
        achados.append(
            {
                "severidade": "ok",
                "titulo": "Bandeja física alinhada em A4 (210 × 297 mm) — Padrão IPP/AirPrint permanece de fábrica",
                "detalhe": (
                    f"A memória SNMP da bandeja já está corretamente em A4 ({largura_mm} × {altura_mm} mm). "
                    f"O atributo IPP media-default ('{media_default}') permanece no padrão regional de fábrica do AirPrint, o que é normal na L4260."
                ),
                "causa": "Bandeja ajustada com sucesso para A4.",
                "acao": "Pode imprimir normalmente em A4 pelo Windows. Se usar AirPrint no celular, confirme A4 antes de enviar.",
            }
        )
    elif eh_a4_snmp and eh_a4_ipp:
        achados.append(
            {
                "severidade": "ok",
                "titulo": "Tamanho de papel padronizado corretamente em A4",
                "detalhe": "Tanto a memória SNMP (210 × 297 mm) quanto o IPP (iso_a4_210x297mm) estão alinhados em A4.",
                "causa": "Configuração consistente.",
                "acao": "Nenhuma ação necessária.",
            }
        )

    # Regra 2: Bandeja vazia / media-empty-report
    if any("media-empty" in r for r in ipp_reasons):
        achados.append(
            {
                "severidade": "aviso",
                "titulo": "Sensor reporta bandeja sem papel (media-empty-report)",
                "detalhe": f"O IPP retornou printer-state-reasons = {ipp_reasons}.",
                "causa": "Alimentador traseiro vazio no momento da coleta ou folha não encostada no sensor.",
                "acao": "Verifique se há papel A4 bem alinhado nas guias laterais da bandeja traseira.",
            }
        )

    # Regra 3: Bits de erro físicos no SNMP
    for bit in bits_erro_snmp:
        achados.append(
            {
                "severidade": "critico",
                "titulo": f"Erro de hardware/status detectado via SNMP: {bit['codigo']}",
                "detalhe": bit["descricao"],
                "causa": "Sinalização ativa no registro hrPrinterDetectedErrorState.",
                "acao": "Inspecione fisicamente a tampa, o caminho do papel ou mensagens no visor da impressora.",
            }
        )

    # Regra 4: Níveis de tinta baixos
    for t in tintas:
        if t["baixo"]:
            achados.append(
                {
                    "severidade": "aviso",
                    "titulo": f"Nível baixo de tinta: {t['nome']} ({t['nivel_pct']}%)",
                    "detalhe": f"Abaixo ou igual ao limite de alerta ({t['limite_baixo_pct']}%).",
                    "causa": "Consumo normal do tanque EcoTank.",
                    "acao": "Confira visualmente o reservatório frontal e reabasteça antes de secar completamente.",
                }
            )

    # Regra 5: Conectividade / IPP TLS
    if not conect.get("ping", {}).get("ok"):
        achados.append(
            {
                "severidade": "critico",
                "titulo": "Falha de resposta ao Ping ICMP",
                "detalhe": conect.get("ping", {}).get("resumo", ""),
                "causa": "Impressora desligada, em suspensão profunda ou IP alterado via DHCP.",
                "acao": "Use a busca automática na rede ou verifique se a impressora está conectada ao Wi-Fi.",
            }
        )

    # Classificação geral de saúde
    severidades = {a["severidade"] for a in achados}
    if "critico" in severidades:
        saude = "CRÍTICO"
    elif "aviso" in severidades:
        saude = "ATENÇÃO"
    else:
        saude = "SAUDÁVEL"

    return {
        "timestamp": dados.get("timestamp"),
        "ip": dados.get("ip"),
        "saude_geral": saude,
        "resumo": {
            "modelo": modelo,
            "hostname": hostname,
            "serial": serial,
            "firmware": firmware,
            "total_paginas": total_paginas,
            "paginas_desde_ligada": paginas_desde_ligada,
            "uptime_segundos": uptime_seg,
            "uptime_formatado": formatar_uptime(uptime_seg),
            "visor_lcd": visor_texto,
            "estado_snmp": estado_snmp,
            "estado_ipp": estado_ipp,
        },
        "tintas": tintas,
        "papel": papel_info,
        "conectividade": {
            "ping": conect.get("ping", {}),
            "portas_tcp": conect.get("portas_tcp", {}),
            "udp_161_snmp": bool(snmp.get("respondendo")),
            "ipp_exige_tls": bool(ipp.get("exige_tls")),
            "tls": conect.get("tls", {}),
            "wifi": web.get("rede_wifi", {}),
        },
        "alertas_brutos": {
            "snmp_error_hex": (esc.get("hrPrinterDetectedErrorState") or {}).get("hex"),
            "snmp_bits_ativos": bits_erro_snmp,
            "snmp_prt_alerts": alertas_snmp,
            "ipp_state_reasons": ipp_reasons,
            "ipp_alert": ipp_attrs.get("printer-alert", []),
            "ipp_alert_description": ipp_attrs.get("printer-alert-description", []),
        },
        "achados": achados,
        "dados_brutos": dados,
    }


def gerar_markdown(relatorio: dict[str, Any]) -> str:
    """Gera um relatório Markdown completo e objetivo em pt-BR."""
    r = relatorio["resumo"]
    p = relatorio["papel"]
    c = relatorio["conectividade"]

    linhas = [
        f"# Relatório de Diagnóstico — {r['modelo']}",
        f"- **Data/Hora:** {relatorio['timestamp']}",
        f"- **IP:** `{relatorio['ip']}` | **Hostname:** `{r['hostname']}` | **Serial:** `{r['serial']}`",
        f"- **Saúde Geral:** **{relatorio['saude_geral']}**",
        f"- **Firmware:** `{r['firmware']}` | **Total de Páginas:** **{r['total_paginas']}** | **Uptime:** {r['uptime_formatado']}",
        "",
        "## Diagnóstico Inteligente",
    ]
    for a in relatorio["achados"]:
        icone = {"critico": "🔴", "aviso": "🟡", "ok": "🟢"}.get(a["severidade"], "ℹ️")
        linhas.append(f"- {icone} **{a['titulo']}**")
        linhas.append(f"  - *Detalhe:* {a['detalhe']}")
        linhas.append(f"  - *Ação:* {a['acao']}")

    linhas.extend(
        [
            "",
            "## Níveis de Tinta (CMYK)",
        ]
    )
    for t in relatorio["tintas"]:
        status = " (BAIXO)" if t["baixo"] else ""
        linhas.append(f"- **{t['nome']}:** {t['nivel_pct']}%{status}")

    linhas.extend(
        [
            "",
            "## Configuração de Papel e Bandeja",
            f"- **Bandeja:** {p['bandeja']}",
            f"- **Memória SNMP:** {p['snmp_largura_mm']} × {p['snmp_altura_mm']} mm → **{p['snmp_formato_detectado']}**",
            f"- **IPP `media-default`:** `{p['ipp_media_default']}`",
            f"- **IPP `media-ready`:** `{p['ipp_media_ready']}`",
            f"- **Suporta A4 / Carta / Duplex:** {p['suporta_a4']} / {p['suporta_carta']} / {p['duplex_suportado']}",
            "",
            "## Conectividade e Portas",
            f"- **Ping:** {'OK' if c['ping'].get('ok') else 'FALHOU'} (média: {c['ping'].get('media_ms')} ms)",
            f"- **UDP 161 (SNMP):** {'Aberta' if c['udp_161_snmp'] else 'Sem resposta'}",
        ]
    )
    for porta, info in c.get("portas_tcp", {}).items():
        linhas.append(f"- **TCP {porta} ({info['servico']}):** {'Aberta' if info['aberta'] else 'Fechada'}")

    return "\n".join(linhas) + "\n"
