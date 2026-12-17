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

## 💡 Projetos que Serviram de Inspiração e Conformidade de Licenças

Este sistema foi escrito **do zero** em Python utilizando protocolos públicos padrão (**RFC 3805 Printer-MIB**, **RFC 2790 Host-Resources-MIB** e **RFC 8010/8011 IPP**), inspirado em ideias, arquiteturas e referências da comunidade nos projetos abaixo.

> **Transparência sobre Direitos Autorais:** **nenhum código-fonte ou arquivo** dos repositórios abaixo é copiado ou redistribuído neste repositório (a pasta `vendor/` é ignorada no `.gitignore`). A integração opcional com o `Ircama/epson_print_conf` ocorre exclusivamente via chamada de processo externo (`subprocess`), caso o próprio usuário opte por clonar o repositório oficial do autor separadamente.

| Projeto | Licença Original | Como serviu de referência (sem redistribuição de código) |
|---|---|---|
| [Ircama/epson_print_conf](https://github.com/Ircama/epson_print_conf) | **EUPL-1.2** *(copyleft)* | Ferramenta externa **opcional** acionada por linha de comando para protocolo `@BDC ST2`, USB D4 e EEPROM (usuário clona à parte sob a licença original). |
| [Zedeldi/epson-printer-snmp](https://github.com/Zedeldi/epson-printer-snmp) | **GPL-3.0** *(copyleft)* | Referência documental de OIDs SNMP corporativos da Epson (`1.3.6.1.4.1.1248...`). |
| [LeFZdev/reinkpy-fix](https://github.com/LeFZdev/reinkpy-fix) | **AGPL-3.0** *(copyleft forte)* | Referência conceitual de compatibilidade entre famílias EcoTank (`L4260` / `ET-2850`). |
| [RxNaison/Epson-Waste-Reset](https://github.com/RxNaison/Epson-Waste-Reset) | **Apache-2.0** *(permissiva)* | Referência conceitual de modelos EcoTank suportados. |
| [agemilsonn/epson-l3250-l4260-reset](https://github.com/agemilsonn/epson-l3250-l4260-reset) | **Apache-2.0** *(permissiva)* | Referência conceitual dedicada às séries Epson L3250 e L4260. |
| [lukasz-kurenda/printer-monitor](https://github.com/lukasz-kurenda/printer-monitor) | **MIT** *(permissiva)* | Inspiração de arquitetura para monitoramento contínuo em segundo plano com SQLite. |
| [enzo-going/print-monitor-local](https://github.com/enzo-going/print-monitor-local) | **MIT** *(permissiva)* | Inspiração para análise de volume de páginas por período e exportação CSV. |
| [Nexuist/Cartriage](https://github.com/Nexuist/Cartriage) | **Sem arquivo `LICENSE`** *(todos os direitos reservados)* | Referência apenas do conceito de auditoria de rede usando o OID padrão público da RFC 3805 (`prtMarkerPowerOnCount`). |

As bibliotecas de terceiros listadas em `requirements.txt` não são redistribuídas aqui — são baixadas diretamente do PyPI pelo usuário sob suas respectivas licenças originais.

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
