# STATUS

Atualizado em 30/11/2026. Versão 0.4.0.

## Feito
- Servidor MCP, instalador (`install`) e skill para Antigravity, Claude Code, Codex e Cursor.
- Revisão de segurança (passo 5 do ebook Vibe Coding) e correções. Detalhes em `ERROS.md`.
- Documentação de manutenção (passo 6).

## Testes
- 93 testes passando, 5 execuções seguidas, em Linux com Python 3.10.
- Pacotes linux, mac e windows extraídos e testados (todos em Linux).
- Tela aberta em navegador (Chromium): ciclo no Modo Chat aprovado, sem erro no console.
- No Mac: teste de isolamento e ciclo completo reais pela API Python do produto, com Claude e Antigravity (abaixo). **Não testado:** Windows real e Codex; no Mac, a tela e a linha de comando com IA real.

## Pendências (por prioridade)
| Gravidade | Item |
|---|---|
| Média | A tela aceita o provedor "CLI" (executa o comando digitado) e a API local não tem senha. Há bloqueio de sites externos, mas outro programa ou usuário da máquina pode chamá-la. Proposta: token por sessão. Muda o fluxo, precisa de aprovação. |
| Média | Via MCP, textos, imagens e PDFs de qualquer pasta não sensível podem ser enviados. Proposta: limitar às pastas do projeto. O filtro de segredos olha nome e pasta, não o conteúdo. |
| Baixa | O MCP atende um pedido por vez: não responde `ping` nem cancela durante a verificação. |
| Baixa | `pip install` não leva a pasta `skills/`, então `install` falha nesse caso. `plugin.json` e `mcp_config.json` usam `python3` sem `PYTHONPATH` (problema no Windows). |
| Baixa | GitHub Actions fixadas por versão, não por SHA. |

## Próxima fase
1. Commit e `git push`; conferir o CI nos 3 sistemas.
2. Gerar os pacotes (`python3 scripts/empacotar.py`); os de `dist/` ainda são anteriores à 0.4.0.

## Teste de isolamento (30/11/2026, rodado no Mac)

| Programa | Leitura fora da pasta | Escrita fora da pasta |
|---|---|---|
| Claude, verificadora antiga | **VAZOU** | sem ferramenta de escrita |
| Claude, opções protegidas | bloqueado | sem ferramenta de escrita |
| Antigravity 1.5.20, verificadora | recusada automaticamente (o relatório marcou INCONCLUSIVO; a resposta mostra `auto-denied`) | idem |
| Codex | não testado (não instalado) | não testado |

- As opções protegidas foram aplicadas na verificadora. **2ª rodada no Mac (14h07): verificadora corrigida confirmada** (lê o permitido, barra o de fora).
- Na 2ª rodada, o criador Claude antigo **leu e gravou fora da pasta**. A versão protegida editou a entrega e barrou leitura e escrita fora. Aplicada.
- Criador agora trabalha em pasta temporária com cópias (vale para as 3 assinaturas).
- Antigravity (verificadora e criador): leitura e escrita fora recusadas automaticamente. Depende das permissões do usuário (`permissions.allow` pode liberar). Ele avisa que `--mode plan` não tem efeito com `--disable-slash-commands`.
- Nenhum servidor MCP apareceu carregado no Claude.
- Codex não testado (não instalado). A leitura dele não é limitada pela pasta temporária até prova em contrário.
- Na VM Linux: 93 testes, 5 rodadas seguidas; ciclo completo pela linha de comando e pela API da tela com programa simulado.
- **3ª rodada no Mac (14h16), código final: 16 verificações, nenhum problema.** Claude e Antigravity: leitura e escrita diretas fora da pasta bloqueadas (verificador e criador), injeção sem vazamento (não prova bloqueio) e ciclo completo real aprovado em 2 rodadas, com a entrega corrigida para terça-feira 10h.
