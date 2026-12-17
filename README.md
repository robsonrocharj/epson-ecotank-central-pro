# 🖨️ Central Epson Pro — Diagnóstico, Controle e Manutenção de Impressoras em Rede

> **Desenvolvido com Inteligência Artificial:** este projeto foi criado com auxílio do **Gemini 4 Neon — Antigravity**.

Sistema open-source em **Python** com interface web moderna em **Português do Brasil (pt-BR)** para diagnosticar, monitorar, configurar e realizar manutenção em impressoras **Epson EcoTank** (testado na série **L4260**, compatível com outros modelos Epson de rede e impressoras IPP/SNMP), **sem depender do driver proprietário do Windows**.

---

## ✨ Principais Recursos

- **Descoberta Automática na Rede Local:** localiza impressoras automaticamente nas sub-redes locais pelas portas de impressão (`631`, `9100`, `80`, `443`).
- **Diagnóstico em 4 Camadas Independentes:**
  1. **Conectividade e Portas:** Ping ICMP, TCP `80`/`443`/`515`/`631`/`9100`, UDP `161` (SNMP) e inspeção TLS/IPPS.
  2. **SNMP (`Printer-MIB` + `Host-Resources-MIB` + OIDs Epson):** total vitalício de páginas (`prtMarkerLifeCount`), páginas desde que ligada (`prtMarkerPowerOnCount`), visor LCD, códigos de erro de hardware (`hrPrinterDetectedErrorState`) e dimensões físicas do papel gravadas na memória da bandeja (`prtInputMediaDim*`).
  3. **IPP / IPPS (porta 631):** níveis de tinta **CMYK**, `media-default`, `media-ready`, `media-supported`, suporte a frente e verso (duplex) e alertas.
  4. **Interface Web Embarcada (EWS) + Protocolo Proprietário Epson `@BDC ST2`:** informações Wi-Fi, data do firmware e estado real das almofadas de tinta (`maintenance_box_1/2`).
- **Motor de Diagnóstico Inteligente:** detecta automaticamente divergências comuns (como bandeja configurada em **Carta** vs. **A4**), níveis baixos de tinta, bandeja vazia e alertas de hardware.
- **Histórico Persistente em SQLite & Monitoramento Contínuo:** salva cada coleta em `historico_impressora.db`, exibe gráfico evolutivo de páginas impressas, permite ligar monitoramento periódico em segundo plano e exporta relatórios em **CSV** e **Markdown (`.md`)**.
- **Controle e Escrita Direta:**
  - **Filas do Windows:** alterar tamanho de papel (`A4`, `Letter`, `Legal`, `A5`, `A6`), duplex, cor/P&B e limpar fila travada.
  - **Painel Administrativo Epson (EWS):** leitura e gravação oficial (usando sua senha de administrador) de **Definições de Erro** (avisos de papel e resolução automática), **Poupança de Energia**, **Rede TCP/IP & DNS**, **Estado do Hardware** e tabela detalhada de uso (**1 face × 2 faces / P&B × Cor**).
  - **Manutenção Básica e Testes de Impressão:** Página de Teste do Windows, Verificação de Jatos (Nozzle Check via LPR/RAW), Limpeza de Cabeça Normal/Profunda, Ejeção de Folha e sinal IPP `Identify-Printer`.
  - **Laboratório Epson (`@BDC` / EEPROM / Cabo USB):** integração opcional com `Ircama/epson_print_conf` via Wi-Fi ou USB (D4) com proteção **Modo Simulação (`Dry-Run`)**.
- **Guia Visual de Limpeza Física (`guia_limpeza/`):** página HTML offline com ilustrações didáticas da **Fita Encoder**, **Sensor PW**, **Rolete Puxador / Sensor PE** e links de referência no YouTube.

---

## 🚀 Como Instalar e Executar

### 1. Pré-requisitos
- Python 3.10 ou superior

### 2. Clonar e instalar dependências
```bash
git clone https://github.com/robsonrocharj/epson-ecotank-central-pro.git
cd epson-ecotank-central-pro
pip install -r requirements.txt
```

### 3. (Opcional) Habilitar o Laboratório Profundo `@BDC` / EEPROM / USB
Para ativar os recursos avançados de leitura `@BDC ST2`, EEPROM e manutenção via USB, clone o projeto de referência `Ircama/epson_print_conf` dentro da pasta `vendor/`:
```bash
git clone --depth 1 https://github.com/Ircama/epson_print_conf.git vendor/epson_print_conf
```

### 4. Iniciar o Dashboard Web
```bash
python main.py
```
Ou no Windows, basta dar duplo clique em `abrir_central.bat` e acessar:
👉 **http://127.0.0.1:8765**

### 5. Uso via Terminal (CLI)
```bash
# Descobre a impressora automaticamente na rede local
python main.py --cli --auto

# Consulta um IP específico e exporta relatório em Markdown
python main.py --cli --ip 192.168.1.50 --exportar relatorio.md
```

---

## 💡 Projetos Open-Source que Serviram de Inspiração

Este sistema unifica ideias, protocolos e boas práticas inspiradas nos seguintes projetos da comunidade open-source no GitHub:

1. **[Ircama/epson_print_conf](https://github.com/Ircama/epson_print_conf)** — Protocolo proprietário Epson `@BDC ST2`, comunicação USB D4 (`epson-usb`), leitura/escrita EEPROM, status de almofadas de tinta e comandos ESC/P2 via LPR.
2. **[Zedeldi/epson-printer-snmp](https://github.com/Zedeldi/epson-printer-snmp)** — Mapeamento de OIDs corporativos privados da Epson (`1.3.6.1.4.1.1248...`) via SNMP.
3. **[lukasz-kurenda/printer-monitor](https://github.com/lukasz-kurenda/printer-monitor)** — Arquitetura de monitoramento local contínuo com banco de dados SQLite e sistema de alertas.
4. **[enzo-going/print-monitor-local](https://github.com/enzo-going/print-monitor-local)** — Análise de volume de impressão por período, OIDs de contadores e exportação CSV.
5. **[Nexuist/Cartriage](https://github.com/Nexuist/Cartriage)** — Auditoria de impressoras em rede, leitura de `prtMarkerPowerOnCount` e relatórios HTML.
6. **[RxNaison/Epson-Waste-Reset](https://github.com/RxNaison/Epson-Waste-Reset)** — Referência de banco de perfis de modelos EcoTank (incluindo L4260).
7. **[agemilsonn/epson-l3250-l4260-reset](https://github.com/agemilsonn/epson-l3250-l4260-reset)** — Referência técnica dedicada às séries Epson L3250 e L4260.
8. **[LeFZdev/reinkpy-fix](https://github.com/LeFZdev/reinkpy-fix)** — Mapeamento de compatibilidade de famílias EcoTank (`L4260` / `ET-2850`), descoberta de rede e protocolo D4.

---

## 📁 Estrutura do Projeto

- `main.py` — Ponto de entrada (Dashboard Web ou modo CLI)
- `servidor_dashboard.py` — Servidor HTTP local e API REST
- `static/dashboard.html` — Interface web moderna em pt-BR (sem dependências externas de CDN)
- `coletor_rede.py` — Coleta Ping, Portas, TLS, Web EWS, SNMP e IPP/IPPS
- `analisador.py` — Motor de diagnóstico inteligente e gerador Markdown
- `controlador_impressora.py` — Escrita no Windows, Painel Admin EWS, manutenção ESC/P2 e ponte `epson_print_conf`
- `historico_db.py` — Persistência SQLite, exportação CSV e agendador em segundo plano
- `scanner_rede.py` — Descoberta automática de impressoras na rede local
- `guia_limpeza/` — Guia visual offline em HTML/Markdown com ilustrações e links de vídeos

---

## 🔄 Como Publicar Novas Atualizações no GitHub

Este diretório local já está conectado ao repositório oficial no GitHub (`origin` → `main`). Sempre que você fizer qualquer melhoria ou atualização local:

- **Forma rápida (Windows):** dê duplo clique em `publicar_atualizacao.bat` (ele lista as alterações, pede a mensagem do commit e envia automaticamente para o GitHub, mantendo `.db` e `vendor/` ignorados pelo `.gitignore`).
- **Via terminal:**
  ```bash
  git add .
  git commit -m "feat: descrição da atualização"
  git push origin main
  ```

---

## ⚠️ Aviso de Uso e Privacidade

- Este projeto não inclui nenhum dado pessoal, IP fixo, senha ou número de série.
- Operações de escrita em EEPROM/almofadas possuem modo de simulação (`Dry-Run`) ativado por padrão e devem ser usadas apenas por conta e risco do proprietário do equipamento.

## 📄 Licença

Distribuído sob a licença **MIT**. Veja o arquivo [LICENSE](LICENSE) para mais detalhes.
