# PDD — Documento de Definição de Processo (Contas a Pagar)

| Campo | Informação |
|---|---|
| **Processo** | Automação Integrada de Contas a Pagar — ContaFacil BPO |
| **Autor** | Kauã David Dantas Mendonça (RA 6326260) |
| **Escopo** | Lotes CSV, ERP Desktop, Catálogo Web, Faturas PDF + Câmbio + Excel, API ERP, Portal Web e E-mail SMTP |
| **Versão** | 1.0 |

---

## 1. Avaliação de Viabilidade de Automação

Cada frente operacional foi pontuada de 1 (baixo) a 5 (alto) para definir o que deve ser robotizado e o que permanece sob decisão humana:

| Frente do Processo | Determinismo | Estrutura dos Dados | Volume | Repetitividade | Estabilidade | Recomendação | Racional |
|---|:---:|:---:|:---:|:---:|:---:|---|---|
| **Triagem de lotes CSV (`lote`)** | 5 | 4 | 5 | 5 | 5 | **Automatizar** | Validações objetivas (CNPJ com 2 DVs, alçadas e regra de interrupção imediata) com alto ganho de velocidade. |
| **Digitação no ERP Legado (`desktop`)** | 5 | 5 | 4 | 5 | 3 | **Automatizar com evidência** | Aplicativo desktop sem API e com layout fixo; PyAutoGUI reduz erros manuais e registra evidências PNG. |
| **Raspagem do catálogo (`catalogo`)** | 5 | 4 | 4 | 5 | 4 | **Automatizar** | Páginas HTML padronizadas com `robots.txt` explícito; coleta rápida via `requests` e `BeautifulSoup`. |
| **Leitura de faturas PDF e câmbio (`faturas`)** | 4 | 3 | 5 | 5 | 4 | **Automatizar com triagem de exceções** | Três leiautes cobertos por Regex e câmbio paralelo; arquivos corrompidos ou anômalos seguem para revisão humana. |
| **Lançamento na API do ERP (`erp`)** | 5 | 5 | 5 | 5 | 3 | **Automatizar com resiliência** | Instabilidades `HTTP 503` são absorvidas por fila concorrente, backoff exponencial e controle de idempotência. |
| **Aprovação no Portal (`portal`)** | 5 | 4 | 4 | 5 | 4 | **Automatizar até o teto de alçada** | Fluxo repetitivo de formulário, iframe, alerta e comprovante; valores acima de `LIMITE_ALCADA` aguardam gestor. |
| **Consolidado diário por e-mail (`email`)** | 5 | 5 | 3 | 5 | 5 | **Automatizar** | Compilação puramente métrica dos artefatos de saída com envio padronizado do Excel em anexo. |
| **Tratativa de exceções financeiras** | 2 | 2 | 2 | 2 | 4 | **Manter humano (HITL)** | Envolve negociação com fornecedor, avaliação de risco e autorização gerencial acima da alçada. |

---

## 2. Comparativo AS-IS vs. TO-BE

### 2.1 Operação Atual (AS-IS — Manual)
- O analista abre individualmente cada CSV de lote, remove formatações manuais, confere CNPJs, verifica categorias em `fornecedores.xlsx` e separa o que pode ser pago.
- Os pagamentos aprovados são redigitados campo a campo na janela do ERP Legado.
- Os preços de referência são consultados página por página no catálogo web.
- Cada fatura PDF é aberta manualmente para extrair número, CNPJ/NIF, datas, valor e contato, seguida de consulta manual das cotações de dólar e euro para preenchimento de planilha.
- As faturas são lançadas uma a uma no ERP corporativo, exigindo novas tentativas manuais quando o serviço retorna erro temporário.
- No Portal de Fornecedores, o analista autentica, percorre todas as páginas, seleciona o centro de custo de cada item elegível, preenche a observação no iframe, confirma o pop-up e anota o protocolo.
- Por fim, redige o resumo operacional e encaminha o Excel por e-mail ao gestor.

### 2.2 Operação Automatizada (TO-BE — Robô ContaFacil)
1. **`lote` (`ProcessadorLotes`):** lê os CSVs de `dados/lotes/`, higieniza espaços/moedas/datas, valida CNPJ, cruza categorias de `fornecedores.xlsx`, aplica as 5 regras em sequência (interrompendo o lote com `break` diante de `ERRO_CRITICO`) e exporta `robo/saida/lote_resultado.csv`.
2. **`catalogo` (`RaspadorCatalogo`):** consulta `/robots.txt` via `RobotFileParser`, respeita `can_fetch` e `Crawl-delay`, percorre a paginação diferenciando preço promocional de regular e gera `robo/saida/catalogo.csv`.
3. **`faturas` (`ProcessadorFaturas`):** obtém `USD-BRL` e `EUR-BRL` em paralelo (`httpx.AsyncClient` + `asyncio.gather`), extrai texto com `pypdf` e Regex, isola pendências, aponta anomalias e monta `robo/saida/relatorio_faturas.xlsx` com 4 abas.
4. **`erp` (`FilaLancamentosERP`):** consulta `estado.json` para evitar reenvio, processa os itens pendentes em `queue.Queue` com múltiplos workers e retry exponencial (`tenacity`) apenas em `503`/rede, gravando `robo/saida/lancamentos_erp.csv`.
5. **`portal` (`AutomacaoPortal`):** usa `WebDriverWait` + `EC` (sem `time.sleep`), exporta todas as pendências em `portal_pendencias.csv`, aprova faturas dentro de `LIMITE_ALCADA` (`Select`, `iframe`, `confirm`, nova aba), marca excedentes como `AGUARDANDO_HUMANO` e grava `portal_aprovacoes.csv`.
6. **`email` (`EnviadorEmailSMTP`):** consolida os totais gerados nas etapas anteriores, anexa `relatorio_faturas.xlsx` e despacha via `smtplib`.
7. **`desktop` (`AutomacaoErpDesktop`):** localiza e ativa a janela do ERP Legado, captura evidência inicial, digita cada pagamento `APROVADO` via área de transferência e `TAB`/`ENTER`, e captura a evidência final.

---

## 3. Fronteira de Decisão: Robô vs. Analista

### Decisões autônomas do robô
- **Lotes:** aprova itens com valor válido, CNPJ regular e dentro dos tetos (`LIMITE_ALCADA` e `LIMITE_MARKETING`); reprova CNPJs inválidos (`REJEITADO_CADASTRO`); interrompe o lote em valores nulos, inválidos ou `<= 0` (`ERRO_CRITICO` + `NAO_PROCESSADO` nos registros seguintes).
- **Faturas e ERP:** realiza conversão cambial (`valor_brl = round(valor_original * cotacao, 2)`), agrupa totais por fornecedor e lança faturas válidas via API REST.
- **Portal:** aprova automaticamente faturas com `valor <= LIMITE_ALCADA`, atribuindo o centro de custo da categoria (`Tecnologia -> CC-100`, `Limpeza -> CC-200`, `Logistica -> CC-300`, `Escritorio -> CC-400`, `Marketing -> CC-500`).

### Itens escalados para atuação humana
- **`AUDITORIA` (lotes):** pagamentos acima de `LIMITE_ALCADA` ou de fornecedores da categoria `Marketing` acima de `LIMITE_MARKETING`.
- **`ERRO_CRITICO` / `NAO_PROCESSADO` (lotes):** arquivos interrompidos exigem saneamento na origem antes de nova submissão.
- **`AGUARDANDO_HUMANO` (portal):** faturas com valor superior a `LIMITE_ALCADA` ou com categoria sem centro de custo mapeado.
- **Aba `pendencias` do Excel:** `ARQUIVO_ILEGIVEL`, `CAMPO_AUSENTE:<campo>` e `FORNECEDOR_NAO_CADASTRADO`.
- **Aba `anomalias` do Excel:** `NUMERO_DUPLICADO`, `VENCIMENTO_ANTES_EMISSAO` e `VALOR_ACIMA_ALCADA`.

---

## 4. Inventário de Sistemas, Parâmetros e Artefatos

| Etapa | Interface / Sistema | Variáveis `.env` Utilizadas | Entradas | Saídas |
|---|---|---|---|---|
| `config` | Ambiente local | `BOT_NAME`, `SEU_RA`, limites, timeouts e URLs | `.env` / variáveis do SO | Console tipado (segredos `****`) + `robo.log` |
| `lote` | Arquivos locais | `LIMITE_ALCADA`, `LIMITE_MARKETING` | `dados/lotes/*.csv`, `dados/fornecedores.xlsx` | `robo/saida/lote_resultado.csv` |
| `desktop` | ERP Legado (Tkinter) | `ERP_DESKTOP_TITULO`, `PYAUTOGUI_PAUSE` | `robo/saida/lote_resultado.csv` (`APROVADO`) | Lançamentos GUI + PNGs em `evidencias/` |
| `catalogo` | Web Catálogo | `CATALOGO_URL`, `BOT_NAME`, `SEU_RA`, `TIMEOUT_SEGUNDOS` | `/robots.txt` e HTML paginado | `robo/saida/catalogo.csv` |
| `faturas` | PDFs + API Câmbio | `COTACAO_API_URL`, `LIMITE_ALCADA`, `TIMEOUT_SEGUNDOS` | `dados/faturas/*.pdf`, `fornecedores.xlsx`, JSON câmbio | `robo/saida/relatorio_faturas.xlsx` |
| `erp` | API REST ERP | `ERP_API_URL`, `ERP_TOKEN`, `MAX_RETRIES`, `ERP_WORKERS`, `TIMEOUT_SEGUNDOS` | `relatorio_faturas.xlsx`, `estado.json` | `lancamentos_erp.csv` + atualização de `estado.json` |
| `portal` | Portal Web | `PORTAL_URL`, `PORTAL_USUARIO`, `PORTAL_SENHA`, `SEU_RA`, `LIMITE_ALCADA`, `SELENIUM_HEADLESS` | Portal autenticado + `estado.json` | `portal_pendencias.csv`, `portal_aprovacoes.csv` + `estado.json` |
| `email` | Servidor SMTP | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USUARIO`, `SMTP_SENHA`, `EMAIL_REMETENTE`, `EMAIL_DESTINATARIO` | Artefatos em `robo/saida/` | E-mail consolidado com `.xlsx` anexo |

---

## 5. Governança, Riscos e Controles

### 5.1 Gestão de alçadas
- `LIMITE_ALCADA` e `LIMITE_MARKETING` são parametrizados externamente (`.env` em desenvolvimento e cofre de segredos em produção), sem valores fixos no código-fonte.
- Alterações nesses tetos são atribuição exclusiva da **Controladoria / Diretoria Financeira** via controle formal de mudanças, nunca do desenvolvedor ou operador de Contas a Pagar.

### 5.2 Segregação de funções (SoD)
- **Exposição atual:** uma mesma automação acumula permissão para lançar títulos no ERP e aprová-los no Portal de Fornecedores, o que eleva o impacto de eventual comprometimento de credencial ou falha de validação.
- **Mitigações recomendadas para produção:**
  1. Segregar contas de serviço distintas e com privilégio mínimo (uma conta apenas para lançamento no ERP e outra restrita à aprovação no Portal dentro da alçada).
  2. Reforçar a validação de alçada também no lado servidor do Portal, acompanhada de auditoria amostral periódica.
  3. Proteger a manutenção de `fornecedores.xlsx` sob responsabilidade de equipe independente de Cadastro e manter logs centralizados imutáveis.

### 5.3 Retomada após interrupção e idempotência
- Cada item concluído nas etapas `erp` e `portal` é salvo imediatamente em `robo/estado/estado.json` sob `threading.RLock` e troca atômica (`NamedTemporaryFile` + `os.fsync` + `os.replace`).
- Em caso de queda de energia, perda de rede ou `Ctrl+C`, a reexecução retoma apenas os itens pendentes. Numa segunda execução completa, itens já gravados saem em `lancamentos_erp.csv` como `JA_LANCADO` (`tentativas = 0`, sem chamada HTTP) e mantêm `centro_custo` e `protocolo` em `portal_aprovacoes.csv`.

### 5.4 Dessincronização entre `estado.json` e sistemas reais
1. **Registro existe no `estado.json`, mas não no servidor** (ex.: ambiente reiniciado com `--reset` ou rollback de banco):
   - *Efeito:* o robô confia no estado local e não reenvia o item.
   - *Ação operacional:* limpar o estado com `--limpar-estado` após qualquer reset; como melhoria futura, validar a existência remota via `GET` antes de pular.
2. **Registro existe no servidor, mas foi perdido no `estado.json`** (ex.: exclusão do arquivo local ou queda de rede após gravação no servidor):
   - *No ERP:* o `POST` recebe `HTTP 409 Conflict`, que é interpretado como `JA_LANCADO` sem retentativa e ressincroniza `estado.json`.
   - *No Portal:* recomenda-se que o servidor oculte faturas já aprovadas ou devolva resposta idempotente, além de substituir o JSON local por banco transacional em produção.

### 5.5 Conformidade com a LGPD
- Endereços de e-mail registrados em logs (tanto de fornecedores quanto remetente/destinatário SMTP) passam por `mascarar_email()` (ex.: `fa***@a***.com.br`).
- Credenciais (`PORTAL_SENHA`, `ERP_TOKEN`, `SMTP_SENHA`) nunca são impressas em texto aberto nem versionadas, aparecendo mascaradas como `****` no comando `config`.
