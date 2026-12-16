# Automação de Contas a Pagar — ContaFacil BPO

Aplicação RPA em Python construída em arquitetura orientada a objetos para operacionalizar a rotina de Contas a Pagar da **ContaFacil BPO**. O robô cobre desde a triagem de lotes CSV e coleta de catálogo de preços até extração de faturas PDF com câmbio assíncrono, lançamentos concorrentes na API REST do ERP, aprovação autenticada no Portal Web, envio de resumo por SMTP e digitação no ERP Legado desktop.

- **Responsável:** Kauã David Dantas Mendonça
- **RA:** `6326260`

---

## Estrutura do Projeto

```text
robo/
├── main.py                      # CLI, menu interativo e OrquestradorRPA (carregamento dinâmico)
├── config/
│   ├── __init__.py              # Exportações públicas de configuração e logging
│   ├── settings.py              # LeitorAmbiente + dataclass imutável Settings com máscara de segredos
│   └── logger.py                # FabricaLogger (rotação 1 MB / 3 backups) + mascarar_email (LGPD)
├── modules/
│   ├── __init__.py              # Metadados do pacote de etapas
│   ├── comum.py                 # ValidadorCNPJ, normalizadores (texto/moeda/data) e gravação CSV
│   ├── estado.py                # GerenciadorEstado com RLock e escrita atômica (NamedTemporaryFile + os.replace)
│   ├── lote.py                  # ProcessadorLotes, StatusLote e geração de lote_resultado.csv
│   ├── catalogo.py              # RaspadorCatalogo (RobotFileParser, Crawl-delay, requests + BS4)
│   ├── faturas.py               # ExtratorFaturaPDF, ClienteCotacoes (asyncio.gather) e GeradorRelatorioExcel
│   ├── erp_api.py               # ClienteErpAPI (tenacity backoff 503) + FilaLancamentosERP (queue + threads)
│   ├── portal.py                # SessaoNavegador + AutomacaoPortal (Selenium WebDriverWait, Select, iframe, abas)
│   ├── email_resumo.py          # ColetorMetricas, FormatadorResumo e EnviadorEmailSMTP (.xlsx em anexo)
│   └── desktop.py               # AutomacaoErpDesktop (PyAutoGUI com FAILSAFE, foco, TAB e prints PNG)
├── tests/
│   ├── test_config.py           # Testes de LeitorAmbiente, Settings e máscara LGPD
│   ├── test_lote.py             # Testes de CNPJ, higienização, break/ERRO_CRITICO, alçada e Marketing
│   ├── test_faturas.py          # Testes de Regex multi-leiaute, fornecedores, anomalias e Excel 4 abas
│   └── test_portal_estado.py    # Testes de centro de custo, persistência idempotente e resumo de e-mail
├── docs/
│   ├── PDD.md                   # Documento de definição do processo (viabilidade, fluxos e governança)
│   └── USO_DE_IA.md             # Histórico de apoio de ferramentas de IA
├── saida/                       # CSVs, relatorio_faturas.xlsx, evidencias/ e logs/
├── .env.example                 # Template de variáveis de ambiente (sem credenciais)
├── .gitignore                   # Regras de exclusão de cache, segredos, estado e logs
├── requirements.txt             # Dependências com versões fixadas
└── README.md
```

### Fluxo ponta a ponta (`python main.py tudo`)

```mermaid
flowchart TD
    L[lote<br/>ProcessadorLotes] --> C[catalogo<br/>RaspadorCatalogo]
    C --> F[faturas<br/>ExtratorFaturaPDF + ClienteCotacoes]
    F --> E[erp<br/>FilaLancamentosERP]
    E --> P[portal<br/>AutomacaoPortal]
    P --> M[email<br/>EnviadorEmailSMTP]
    L -. registros APROVADO .-> D[desktop<br/>AutomacaoErpDesktop]
    E <--> S[(estado.json)]
    P <--> S
```

---

## Preparação do Ambiente

Requer **Python 3.10+** e navegador **Google Chrome** (ou **Microsoft Edge** como fallback) para a etapa `portal`.

```powershell
# A partir da raiz do projeto
python -m venv .venv
.\.venv\Scripts\pip.exe install -r robo/requirements.txt
Copy-Item robo\.env.example robo\.env
```

Preencha as credenciais e parâmetros locais em `robo/.env` (arquivo ignorado pelo Git):
- Identificação e execução: `BOT_NAME`, `SEU_RA`, `MAX_RETRIES`, `TIMEOUT_SEGUNDOS`, `MODO_PRODUCAO`, `ERP_WORKERS`
- Alçadas financeiras: `LIMITE_ALCADA` (`10000.00`), `LIMITE_MARKETING` (`5000.00`)
- Endpoints dos sistemas: `BASE_URL`, `PORTAL_URL`, `CATALOGO_URL`, `COTACAO_API_URL`, `ERP_API_URL`
- Credenciais: `PORTAL_USUARIO`, `PORTAL_SENHA`, `ERP_TOKEN`
- Correio eletrônico: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USUARIO`, `SMTP_SENHA`, `EMAIL_REMETENTE`, `EMAIL_DESTINATARIO`
- Interface web/desktop: `SELENIUM_HEADLESS`, `ERP_DESKTOP_TITULO`, `PYAUTOGUI_PAUSE`

Conferência das configurações (tipos validados e segredos exibidos como `****`):

```powershell
cd robo
..\.venv\Scripts\python.exe main.py config
```

---

## Como Executar

1. Suba o ambiente de sistemas-alvo na raiz do repositório:
   ```powershell
   .\.venv\Scripts\python.exe sistema/servidor.py --reset
   ```
2. Dentro de `robo/`, execute o menu interativo ou dispare etapas isoladas pela CLI:
   ```powershell
   cd robo
   ..\.venv\Scripts\python.exe main.py                     # menu interativo
   ..\.venv\Scripts\python.exe main.py tudo                # pipeline completo
   ..\.venv\Scripts\python.exe main.py tudo --limpar-estado
   ..\.venv\Scripts\python.exe main.py lote
   ..\.venv\Scripts\python.exe main.py catalogo
   ..\.venv\Scripts\python.exe main.py faturas
   ..\.venv\Scripts\python.exe main.py erp
   ..\.venv\Scripts\python.exe main.py portal
   ..\.venv\Scripts\python.exe main.py email
   ```
3. Para lançar os pagamentos aprovados no ERP Legado, abra antes `python sistema/erp_desktop.py` e depois rode:
   ```powershell
   ..\.venv\Scripts\python.exe main.py desktop
   ```
4. Para executar a suíte de testes unitários offline:
   ```powershell
   ..\.venv\Scripts\pytest.exe -v
   ```

---

## Escolhas de Arquitetura e Limitações

### Escolhas técnicas adotadas

1. **Despacho declarativo com carregamento sob demanda (`main.py`)**
   - Em vez de importar todas as bibliotecas pesadas no topo do entrypoint ou manter uma cascata de `if/elif`, `OrquestradorRPA` consulta o dicionário `ETAPAS_MODULARES` e carrega cada etapa via `importlib.import_module` somente quando solicitada. Isso mantém comandos leves (`config`, `lote`) rápidos e viabiliza testes em ambientes sem interface gráfica.
2. **Núcleo de utilitários compartilhados (`modules/comum.py`)**
   - Validação de CNPJ (`ValidadorCNPJ`), normalização de moeda/data/texto, leitura segura de células e gravação padronizada de CSV ficam centralizados em `modules/comum.py`, evitando divergências de regra entre `lote`, `catalogo`, `faturas`, `erp_api` e `portal`.
3. **Persistência atômica com `NamedTemporaryFile` + `os.replace` e `RLock` (`modules/estado.py`)**
   - Como os workers concorrentes da etapa `erp` atualizam o arquivo de estado item a item, o `GerenciadorEstado` serializa o acesso via `threading.RLock` e grava em arquivo temporário no mesmo diretório seguido de `os.fsync` e `os.replace`, impedindo corrupção do JSON mesmo sob interrupção abrupta (`Ctrl+C`).
4. **Câmbio concorrente com `asyncio.gather` (`modules/faturas.py`) e fila produtor-consumidor com `tenacity` (`modules/erp_api.py`)**
   - As consultas `USD-BRL` e `EUR-BRL` rodam simultaneamente via `httpx.AsyncClient`, reduzindo o tempo total de espera pela metade. No ERP, `FilaLancamentosERP` evita corrida entre faturas duplicadas no mesmo lote e delega ao `tenacity` o backoff exponencial restrito a falhas transitorias (`HTTP 503` e erros de rede), sem repetir `400`, `401` ou `409`.
5. **Preenchimento independente de layout de teclado no ERP Desktop (`modules/desktop.py`)**
   - No Windows ABNT2, `pyautogui.write()` costuma falhar com caracteres como `/` em datas e CNPJs. O envio via área de transferência (`pyperclip` + `Ctrl+A` + `Ctrl+V`) combinado com `TAB` e `ENTER` mantém a automação 100% pela GUI sem erros de digitação.

### Limitações atuais e caminhos de evolução

1. **Foco inicial por deslocamento relativo em `modules/desktop.py`**
   - *Restrição:* embora a janela do ERP Legado seja localizada pelo título via `pygetwindow`, o clique no campo `ID do pagamento` usa offset fixo (`top + 92`), sujeito a variação em escalas altas de DPI do Windows.
   - *Evolução sugerida:* localizar o campo por ancoragem visual (`pyautogui.locateCenterOnScreen`) ou via árvore de acessibilidade do Windows (`pywinauto` / UI Automation).
2. **Estado local sem reconciliação prévia com o servidor (`modules/estado.py`)**
   - *Restrição:* se os sistemas-alvo forem reiniciados com `--reset` sem rodar `--limpar-estado`, o robô assume que os itens gravados em `estado.json` já foram processados.
   - *Evolução sugerida:* consultar o status remoto (`GET`) antes de pular um item e migrar a persistência local em JSON para um banco transacional (SQLite ou PostgreSQL).
3. **PDFs digitalizados sem camada de texto (`modules/faturas.py`)**
   - *Restrição:* `pypdf` lê apenas texto nativo; documentos escaneados caem em `pendencias` como `ARQUIVO_ILEGIVEL`.
   - *Evolução sugerida:* acionar OCR (`pytesseract` + `pdf2image` ou serviço de Document AI) como fallback antes de classificar um arquivo como ilegível.
