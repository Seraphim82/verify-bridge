<p align="center"><img src="docs/logo-fundo-preto.png" alt="Verify Bridge" width="520"></p>

<h1 align="center">Verify Bridge</h1>

[![Testes](https://github.com/Seraphim82/verify-bridge/actions/workflows/testes.yml/badge.svg)](https://github.com/Seraphim82/verify-bridge/actions/workflows/testes.yml)

## ⬇️ Baixar (versao mais recente)

| Sistema | Download | Como abrir |
|---|---|---|
| **Windows** | [verify-bridge-windows.zip](https://github.com/Seraphim82/verify-bridge/releases/latest/download/verify-bridge-windows.zip) | Extrair e dar dois cliques em `Abrir-Windows.bat` |
| **Mac** | [verify-bridge-mac.zip](https://github.com/Seraphim82/verify-bridge/releases/latest/download/verify-bridge-mac.zip) | Extrair e dar dois cliques em `Abrir-Mac.command` |
| **Linux** | [verify-bridge-linux.zip](https://github.com/Seraphim82/verify-bridge/releases/latest/download/verify-bridge-linux.zip) | Extrair e rodar `./Abrir-Linux.sh` |
| **Apresentacao (PDF)** | [Verify-Bridge-Apresentacao.pdf](https://github.com/Seraphim82/verify-bridge/releases/latest/download/Verify-Bridge-Apresentacao.pdf) | Explica tudo, com comparacao entre versoes |

Requisito: Python 3.10+. O programa dentro dos tres pacotes e o mesmo; muda so o atalho e o LEIA-ME.

**Versoes anteriores (tags):** [todas as Releases](https://github.com/Seraphim82/verify-bridge/releases) · [todas as tags](https://github.com/Seraphim82/verify-bridge/tags) — `v0.4.0` (MCP, instalador e skill), `v0.3.3`, `v0.3.2`, `v0.3.1`, `v0.3.0`, `v0.2.0` (ultima com o exemplo do peixe).

Para gerar os pacotes localmente: `python3 scripts/empacotar.py` (saem em `dist/`).

---

Coletor e conector de **verificacao cega** entre um **Agente Criador** e um **Agente Verificador** de IA, com loop automatico de correcoes.

- **Stack:** Python 3.10+ (somente biblioteca padrao, **zero dependencias externas**).
- **Entrada:** arquivo `.md` + artefatos vindos do agente criador.
- **Filtro cego:** no Markdown do pedido, remove justificativas, explicacoes, blocos de codigo e comentarios do criador; tambem bloqueia arquivos de codigo-fonte antes de enviar ao verificador. **O filtro nao corta o conteudo das entregas:** o que estiver dentro delas (inclusive explicacoes que o criador escreveu junto) vai para o verificador.
- **Classificacao objetiva:** rubrica baseada em criterios extraidos do pedido inicial + validacao deterministica de severidade (`critico`, `moderado`, `aceitavel`).
- **Saida:** prompt enxuto e direto com apenas as correcoes obrigatorias para o criador, repetindo em loop ate que nao restem falhas criticas nem moderadas.

## Arquitetura

| Modulo | Responsabilidade |
|---|---|
| `verify_bridge/models.py` | Tipos, enums (`Severity`, `LoopStopReason`, etc.) e dataclasses imutaveis. |
| `verify_bridge/sanitizer.py` | Le o MD e arquivos do criador, remove justificativas/codigo, valida magic bytes e dimensoes de imagens, atribui rotulos neutros (`REF-1`, `OUT-1`). |
| `verify_bridge/packet.py` | Compila o pacote cru enxuto (minimo de tokens, zero vies). |
| `verify_bridge/rubric.py` | Prompt de sistema curto e schema JSON estrito para a IA verificadora. |
| `verify_bridge/evaluator.py` | Parsing resiliente da resposta + regras deterministicas de coerencia e aprovacao. |
| `verify_bridge/feedback.py` | Gera o prompt direto de correcao para o agente criador. |
| `verify_bridge/adapters.py` | Conectores prontos para OpenAI-compatible, Anthropic, Gemini, CLI isolado e callables Python; execucao de CLI cancelavel. |
| `verify_bridge/subscriptions.py` | Conectores por **assinatura sem API**: Claude Code, Antigravity e Codex (status, login, verificador cego e criador). |
| `verify_bridge/manual.py` | **Modo Chat** assistido: a tela entrega o pedido pronto e recebe a resposta colada do chat. |
| `verify_bridge/mcp_server.py` | **Servidor MCP (stdio)** para o agente Criador acionar verificacao cega direto da conversa ativa, mantendo 100% do contexto. |
| `verify_bridge/installer.py` | Instalador de 1 comando (`install`) para registrar MCP + Skill no Antigravity, Claude Code, Codex e Cursor. |
| `skills/verify-bridge/SKILL.md` | Skill universal (Agent Skills) que ensina qualquer agente a usar o `verify-bridge` em loop sem perder o contexto. |
| `verify_bridge/orchestrator.py` | Motor do loop (`verify_once`, `run_verification_loop`) com retry de JSON, protecao contra estagnacao e limite de rodadas. |
| `verify_bridge/cli.py` | CLI (`mcp`, `install`, `ui`, `compile`, `verify`, `loop`). |

## Como a severidade e decidida

1. A IA verificadora recebe apenas `PEDIDO_INICIAL`, `CRITERIOS_EXPLICITOS` (se existirem) e os artefatos rotulados de forma neutra (`REF-1`, `OUT-1`).
2. Ela decompoe o pedido em **criterios atomicos** com peso (`essencial`, `importante`, `detalhe`) e aponta cada falha em JSON estruturado como `critico`, `moderado` ou `aceitavel`.
3. O `evaluator.py` aplica garantias deterministicas em codigo:
   - Se um criterio `essencial` falhar, qualquer achado vinculado e promovido a `critico` (e se nenhum achado foi emitido, um `critico` e sintetizado).
   - Se um criterio `importante` falhar sem achado, um `moderado` e sintetizado.
   - A rodada so e `APROVADO` quando o parecer avalia pelo menos um criterio, cobre todos os criterios explicitos (`E1`, `E2`, etc.) e tem **`critico == 0` e `moderado == 0`**. Criterios explicitos sao obrigatorios.

A verificacao para se algum arquivo listado estiver ausente ou for bloqueado. O pacote tem limite total de 64 MiB, alem dos limites por arquivo.

Para avaliar PDFs por API, selecione o conector Anthropic ou Gemini. O conector compativel com OpenAI recusa rodadas com documentos PDF.

## Uso rapido

### Usar direto na conversa do seu agente (MCP + Skill — recomendado)

Use `verify_prepare` para conferir o pedido sanitizado, os criterios numerados e os arquivos aceitos ou bloqueados antes de chamar `verify_delivery`. A previa e local e nao consome rodada. `ready` confirma as checagens do pacote, enquanto a cobertura do teste depende das evidencias anexadas.

Mantem a **IA Criadora dentro da conversa viva** (com todo o contexto, decisoes e arquivos do projeto) enquanto o `verify-bridge` abre uma **conversa 100% nova e cega** na IA Verificadora e devolve o parecer direto no chat atual.

```bash
cd verify-bridge
python3 -m verify_bridge install          # detecta e configura Antigravity, Claude Code, Codex e Cursor
python3 -m verify_bridge install --dry-run # opcional: mostra o que sera alterado sem gravar nada
python3 -m verify_bridge install --allow-dir ~/MeusProjetos  # pastas de onde o MCP pode enviar arquivos
```

**Pastas do MCP:** o agente so consegue enviar arquivos que estejam nas pastas que **voce** liberar com `--allow-dir` (repita para varias; a nova lista substitui a anterior, e reinstalar sem o parametro a mantem). Sem nenhuma pasta, nenhum arquivo e enviado; so texto passado direto. Atalhos que saem da pasta sao bloqueados, e o disco ou a pasta pessoal inteira nao sao aceitos. Para o Antigravity verificar o que ele gera, libere tambem a pasta `brain` dele (ex.: `~/.gemini/antigravity/brain`). O limite vale para o envio pelo MCP; ele nao restringe o que o proprio agente le ou grava no computador.

**Pedido de acesso:** quando falta uma pasta, a IA pede pelo MCP (`verify_request_access`) e o pedido aparece no quadro **Pedidos de acesso** da tela (`python3 -m verify_bridge ui`). Voce aprova ou recusa com um clique; a aprovacao vale 2 horas e pode ser revogada antes. A IA nao consegue aprovar sozinha, e disco inteiro, pasta pessoal e pastas de segredo sao recusados. Os pedidos ficam em `~/.verify-bridge` (ou `VERIFY_BRIDGE_HOME`).

**Trechos de codigo:** arquivo de codigo inteiro continua bloqueado. Pelo MCP, a IA pode mandar ate 5 trechos de ate 40 linhas, cada um ligado a um criterio (`E1`, `E2`...); a ponte tira comentarios, docstrings e valores que parecem segredo (nomes em ingles e em portugues, como `senha`) antes de enviar.

O registro aponta para esta pasta: se mover ou renomear, rode o `install` de novo. Quem preferir pode instalar antes com `pip install .` (em um ambiente virtual) e rodar o mesmo comando.

Depois de reiniciar o agente (ou recarregar os servidores MCP), basta pedir na propria conversa:
> *"Manda para verificacao cega no verify-bridge"* ou *"Confere essa entrega com outra IA"*.

**Seguranca:** a verificacao falha de proposito quando nao ha entrega valida, quando a resposta da verificadora e ambigua e, via MCP, quando qualquer arquivo listado e bloqueado ou esta ausente. Arquivos e pastas de segredo conhecidos (`.env`, `.ssh`, chaves SSH, `credentials`) nao sao enviados. Arquivo de texto que pareca conter senha ou chave tambem e bloqueado, com aviso da linha. A chave de API do ambiente so vai para o endereco oficial; para liberar outro host (ex.: OpenRouter), defina `VERIFY_BRIDGE_ALLOWED_HOSTS=openrouter.ai`. Tambem sao bloqueadas as pastas de credenciais de nuvem (`.gcloud`, `.config/gcloud`, `.azure`) e os arquivos de login e configuracao dos agentes; o restante das pastas deles (como as entregas do Antigravity em `.gemini/antigravity/brain`) continua liberado. Chave oficial so na porta padrao do HTTPS (443). O instalador guarda em `*.verify-bridge.bak` cada configuracao como estava antes da primeira alteracao.

**Assinatura Claude:** exige Claude Code 2.1.248 ou mais novo (`claude update`), porque o verificador e o criador rodam em modo restrito. O criador trabalha em uma pasta temporaria com copias; so as entregas voltam. Para conferir o isolamento no seu computador (usa so arquivos falsos e um pouco da cota): `python3 scripts/teste_isolamento.py`.

Para remover o registro do MCP e a Skill sem afetar suas outras configuracoes:
```bash
python3 -m verify_bridge install --uninstall
```

### Abrir a tela visual (conectar as duas IAs no navegador)

- **No Finder (Mac):** de duplo clique em `Abrir-Mac.command` dentro da pasta `verify-bridge/`.
- **Ou no Terminal:**
```bash
cd verify-bridge   # a pasta extraida do .zip ou clonada
python3 -m verify_bridge ui
```
Abre automaticamente o navegador em `http://127.0.0.1:8765`, com uma senha no final do endereco (nova a cada abertura). Se fechar a aba, copie o endereco **completo** mostrado no Terminal e nao o compartilhe. Na tela voce linka a **IA 1 (Criadora)** e a **IA 2 (Verificadora)** (assinatura Claude/Google/ChatGPT sem chave de API, Modo Chat, APIs Gemini/OpenAI/Ollama/Claude ou CLI local), envia o `.md` + arquivos e acompanha as rodadas ao vivo.

### Via Terminal (CLI)

```bash
cd verify-bridge

# 1. Abrir a tela visual
python3 -m verify_bridge ui

# 2. Inspecionar apenas o pacote cru gerado (com auditoria local do que foi removido)
python3 -m verify_bridge compile examples/pedido_exemplo.md --audit

# 3. Rodar uma verificacao cega com Gemini, OpenAI, Anthropic ou CLI local
GEMINI_API_KEY=... python3 -m verify_bridge verify pedido.md --ref ref.png --out out.png --provider gemini
OPENAI_API_KEY=... python3 -m verify_bridge verify pedido.md --ref ref.png --out out.png --provider openai --model gpt-4o
python3 -m verify_bridge verify pedido.md --ref ref.png --out out.png --provider cli --cli-cmd "meu-agente-verificador {packet_file}"

# 4. Rodar o loop completo criador <-> verificador
python3 -m verify_bridge loop pedido.md --ref ref.png --out out.png \
  --provider gemini \
  --creator-cmd "meu-agente-criador {correction_file}" \
  --max-iter 5 \
  --report-out relatorio.json

# 5. Rodar testes automatizados
python3 -m unittest discover -s tests -t . -v
```

## Uso como biblioteca Python

```python
from pathlib import Path
from verify_bridge import (
    CreatorSubmission,
    GeminiVerifier,
    LoopConfig,
    CallableCreator,
    run_verification_loop,
)

result = run_verification_loop(
    initial_submission=CreatorSubmission(
        markdown_path=Path("pedido_criador.md"),
        reference_files=(Path("ref.png"),),
        deliverable_files=(Path("out.png"),),
    ),
    verifier=GeminiVerifier(model="gemini-2.5-flash"),
    creator=CallableCreator(meu_agente_criador),
    config=LoopConfig(max_iterations=5, stagnation_limit=2),
)
print(result.approved, result.stop_reason)
```

## Licenca

[MIT](LICENSE): pode usar, modificar e redistribuir, mantendo o aviso de copyright.
