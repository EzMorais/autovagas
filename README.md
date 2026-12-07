# AutoVagas

Pipeline open source para busca, filtragem, geração e auditoria de currículos personalizados por vaga usando qualquer provedor de LLM.

## O que o AutoVagas faz

1. **Estrutura seu perfil e suas regras** em arquivos YAML simples (`perfil.yaml`, `regras.yaml`, `llm.yaml`).
2. **Registra e busca vagas** via texto livre (`autovagas vaga add`), importação CSV ou fontes plugáveis (como `FonteGupy`, lendo `__NEXT_DATA__` público).
3. **Filtra deterministicamente** por cidade, modalidade (`presencial`, `hibrido`, `remoto`), palavras-chave por área, empresas bloqueadas, idade da publicação e duplicatas.
4. **Gera currículos personalizados** com um LLM **redator** mantendo estritamente os fatos do seu perfil, e renderiza HTML limpo (1 página A4) com conversão opcional para PDF via Playwright Chromium.
5. **Audita em duas camadas** antes de marcar como `PRONTA`:
   - **Auditoria determinística:** bloqueia frases proibidas, verifica tamanho do resumo e detecta números, siglas, ferramentas ou empresas ausentes do perfil.
   - **Auditoria por LLM:** um segundo modelo/papel compara o texto gerado contra o perfil e solicita até N rodadas de correção (se reprovar, marca `PENDENTE_REVISAO`).
6. **Interface web local (`autovagas app`) e modo demonstração (`autovagas demo`):** painel com cards clicáveis, gráficos SVG por dia e por área, CRUD de vagas com extração por LLM, pré-visualização e auditoria do currículo, execução ao vivo da pipeline, editores de `perfil.yaml`, `regras.yaml` e `llm.yaml` (com teste de conexão), assistente de primeiro uso e modo claro/escuro responsivo.
7. **Hub estático opcional (`autovagas hub`):** gera arquivo HTML único (`saida/hub.html`) para visualização offline ou compartilhamento local.

## Instalação

Requer **Python 3.11+**.

```bash
git clone https://github.com/seu-usuario/autovagas.git
cd autovagas
pip install -e .
```

Para gerar PDFs automaticamente com Playwright Chromium:

```bash
pip install -e ".[pdf]"
playwright install chromium
```

Se o Playwright não estiver instalado, o AutoVagas salva o currículo em HTML normalmente e exibe um aviso orientando como gerar o PDF.

## Configuração rápida

Na pasta onde você deseja gerenciar suas candidaturas:

```bash
autovagas init
```

Isso cria `perfil.yaml`, `regras.yaml` e `llm.yaml` com dados fictícios de exemplo (`Maria Exemplo`). Edite-os com seus dados reais. Esses arquivos já estão no `.gitignore` para evitar vazamento acidental.

## Configurando LLMs (`llm.yaml`)

Nunca coloque chaves de API dentro do `llm.yaml` — informe apenas o nome da variável de ambiente em `api_key_env`. Você pode atribuir provedores diferentes para `redator`, `auditor` e `extrator`, além de listar fallbacks em ordem de prioridade (com retry e backoff automático).

### 1. Provedores compatíveis com OpenAI (`tipo: openai`)

Funciona com OpenAI, OpenRouter, Groq, DeepSeek, Together, LM Studio e Ollama (`/v1`):

```yaml
provedores:
  openai_padrao:
    tipo: openai
    modelo: gpt-4o-mini
    base_url: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY

  openrouter_gratis:
    tipo: openai
    modelo: meta-llama/llama-3.1-8b-instruct:free
    base_url: https://openrouter.ai/api/v1
    api_key_env: OPENROUTER_API_KEY

  lm_studio_local:
    tipo: openai
    modelo: qwen2.5-7b-instruct
    base_url: http://localhost:1234/v1
```

### 2. Anthropic (`tipo: anthropic`)

```yaml
provedores:
  claude_auditor:
    tipo: anthropic
    modelo: claude-haiku-5-5
    api_key_env: ANTHROPIC_API_KEY
```

### 3. Google Gemini (`tipo: gemini`)

```yaml
provedores:
  gemini_flash:
    tipo: gemini
    modelo: gemini-2.0-flash
    api_key_env: GEMINI_API_KEY
```

### 4. Ollama nativo (`tipo: ollama`)

```yaml
provedores:
  ollama_local:
    tipo: ollama
    modelo: llama3.1
    base_url: http://localhost:11434
```

### 5. Comando externo via stdin (`tipo: cli`)

```yaml
provedores:
  cli_local:
    tipo: cli
    comando: ["opencode", "run", "-m", "modelo-desejado"]
```

## Interface web (`autovagas app`) e demonstração (`autovagas demo`)

Para testar imediatamente com dados 100% fictícios (~25 vagas, currículos gerados pelo LLM falso) e abrir a interface web local:

```bash
autovagas demo --pasta ./demo
autovagas app --pasta ./demo
```

Para usar na sua pasta de trabalho atual (se ainda não houver `perfil.yaml`, o assistente de 3 passos será aberto automaticamente):

```bash
autovagas app
```

O servidor escuta apenas em `http://127.0.0.1:8765` com verificação de `Origin` nas requisições `POST` e escapamento completo de conteúdo de anúncios. Opções úteis: `--port 8765`, `--no-open` e `--pasta <dir>`.

## Telas

| Painel (modo claro) | Painel (modo escuro) |
| --- | --- |
| ![Painel claro](docs/prints/painel-claro.png) | ![Painel escuro](docs/prints/painel-escuro.png) |

| Lista e filtros de vagas | Detalhe da vaga, auditoria e currículo |
| --- | --- |
| ![Vagas](docs/prints/vagas.png) | ![Detalhe da vaga](docs/prints/vaga-detalhe.png) |

| Pipeline com log ao vivo | Editor de perfil (`perfil.yaml`) |
| --- | --- |
| ![Pipeline](docs/prints/pipeline.png) | ![Perfil](docs/prints/perfil.png) |

| Provedores e papéis de LLM (`llm.yaml`) | Painel responsivo (390 px) |
| --- | --- |
| ![LLMs](docs/prints/llms.png) | ![Painel celular](docs/prints/painel-celular.png) |

## Fluxo de uso pela CLI

```bash
# 1. Adicionar uma vaga a partir de um arquivo .txt (ou use --llm falso para testar sem API)
autovagas vaga add --url "https://portal.exemplo.com/vaga/1" --texto exemplos/vaga-exemplo.txt

# 2. Executar busca (opcional), filtragem, geração e auditoria
autovagas rodar

# Para testar localmente sem chamadas externas de LLM:
autovagas rodar --llm falso

# 3. Preparar envio manual (abre o link da vaga e copia o caminho do PDF/HTML)
autovagas enviar 1

# 4. Atualizar status manualmente
autovagas status 1 ENVIADA --obs "Candidatura concluída no portal"

# 5. Abrir o Hub de acompanhamento (ou servir localmente)
autovagas hub
autovagas hub --serve --port 8765
```

Importação e exportação CSV:

```bash
autovagas vaga import-csv minhas_vagas.csv
autovagas vaga export-csv dados/vagas.csv
```

## Limites éticos e de segurança

- **Nunca inventar experiências:** o redator e o auditor são instruídos a usar exclusivamente fatos presentes em `perfil.yaml`, reforçados por verificações determinísticas de números, siglas, ferramentas, empresas e frases proibidas.
- **Nunca burlar proteções:** o AutoVagas **não** automatiza resolução de CAPTCHA, testes de personalidade, criação de contas/senhas ou fluxos pagos. Vagas com essas exigências recebem o status `PENDENTE` com o motivo registrado para decisão e ação manual do usuário.
- **Privacidade:** `perfil.yaml`, `regras.yaml`, `llm.yaml`, `.env`, `dados/`, `saida/`, `*.db` e `*.pdf` são ignorados pelo `.gitignore`.

## Desenvolvimento e testes

```bash
pip install -e ".[dev]"
pytest
```

## Licença

MIT — consulte [LICENSE](LICENSE).
