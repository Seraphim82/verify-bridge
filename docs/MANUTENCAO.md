# Manutenção

## Visão geral e stack
Ponte de verificação cega entre uma IA criadora e uma verificadora. Python 3.10+, só biblioteca padrão. Tela em HTML, CSS e JS puros. Sem banco de dados e sem login próprio.

## Como rodar
- Tela: `python3 -m verify_bridge ui`
- MCP: `python3 -m verify_bridge mcp` · Instalar: `python3 -m verify_bridge install --dry-run`

## Mapa
`verify_bridge/`: `sanitizer` (filtro cego), `evaluator` (veredito), `orchestrator` (ciclo), `adapters` e `subscriptions` (conectores), `endpoints` (destino das chaves), `mcp_server`, `installer`, `web/`.

## Como mudar
- Tela: `web/static/`. Sem `<script>` embutido (a política de segurança bloqueia).
- Campo novo no MCP: `TOOLS_SCHEMA`, validação (`_arg_bool`, `_arg_int`) e teste.
- Regra de aprovação: `evaluator.py` e `rubric.py`, sempre com teste do caminho de erro.

## Como testar
`python3 -m unittest discover -s tests -t .` e `python3 scripts/empacotar.py --testar mac`

## Proteções que não podem ser removidas
Aprovação em falha fechada · filtro de segredos · chave só para host autorizado e sem redirecionamento · checagem de Host/Origin/Content-Type · cabeçalhos de segurança · arquivos de execução não executáveis · backup no instalador · provedor `cli` proibido no MCP.

## Segredos
Nunca versionar `.env`, chaves, logs ou backups.
