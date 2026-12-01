# STATUS

Atualizado em 30/11/2026. Versão 0.4.0.

## Feito
- Servidor MCP, instalador (`install`) e skill para Antigravity, Claude Code, Codex e Cursor.
- Revisão de segurança (passo 5 do ebook Vibe Coding) e correções. Detalhes em `ERROS.md`.
- Documentação de manutenção (passo 6).
- Commit `93cd07b` enviado ao GitHub (`git push` feito).
- Revisão cruzada do Antigravity antes da release: itens conferidos, etapas 1 (correções) e 2 (preparação da versão) no commit `9a48f6c`; etapa 3 (pastas permitidas no MCP e senha da tela, aprovada em 30/11) no commit `615638a`, enviado ao GitHub. Detalhes em `ERROS.md`.
- Correções do Modo Chat achadas no teste no Mac (itens 22 e 23 do `ERROS.md`), **ainda sem commit**.

## Testes
- 132 testes passando em Linux com Python 3.10 (93 anteriores + 11 em `tests/test_prerelease.py` + 19 em `tests/test_acesso.py` + 9 em `tests/test_modo_chat.py`).
- Modo Chat corrigido: tela testada em Chromium sem janela (25 verificações, 5 rodadas), com respostas simuladas.
- No Mac, no `615638a`: 123 testes passando (Python 3.15.2); pelo MCP, no Claude Code e no Antigravity, arquivo permitido verificado por IA real e arquivo de fora bloqueado; tela abre, nega acesso sem senha e o Modo Chat chega ao aviso final. **Não testado no Mac:** as correções do Modo Chat.
- Etapa 3: tela testada em Chromium sem janela (13 verificações, 8 rodadas: com e sem senha, filtro, ciclo no Modo Chat, imagens, download, parar, console sem erros); MCP registrado pelo `install` bloqueou arquivo de fora, mesmo com `base_dir="/"`.
- `pip install .` real em ambiente virtual (Linux): `install` configurou o Claude Code em uma pasta de teste e o servidor MCP registrado respondeu. Na versão `93cd07b` o mesmo teste falhava.
- Pacotes linux, mac e windows extraídos e testados (todos em Linux).
- Tela aberta em navegador (Chromium): ciclo no Modo Chat aprovado, sem erro no console.
- No Mac: teste de isolamento e ciclo completo reais pela API Python do produto, com Claude e Antigravity (abaixo). **Não testado:** Windows real e Codex; no Mac, a linha de comando com IA real.

## Pendências (por prioridade)
| Gravidade | Item |
|---|---|
| Baixa | Senha da tela: protege contra quem não tem acesso aos seus processos. Um programa rodando como o seu usuário ainda pode obtê-la, e o endereço pode aparecer por um instante na lista de processos ao abrir o navegador. |
| Baixa | Pastas do MCP limitam o envio pela ponte, não o agente: um agente com acesso aos seus arquivos poderia copiar um arquivo para uma pasta liberada ou editar a própria configuração. A skill manda não fazer isso, mas é instrução, não trava. |
| Baixa | O MCP atende um pedido por vez: não responde `ping` nem cancela durante a verificação. |
| Baixa | Os conectores reabrem os arquivos na hora do envio: um arquivo trocado depois da checagem não é checado de novo. |
| Baixa | Tela sem senha: além do aviso "Acesso negado", os quadros ficam em "Verificando assinatura...". |
| Baixa | Testes no Python 3.15 mostram `ResourceWarning` de respostas HTTP de erro não fechadas (sem falha). |
| Baixa | `plugin.json` e `mcp_config.json` usam `python3` sem `PYTHONPATH` (problema no Windows). |
| Baixa | GitHub Actions fixadas por versão, não por SHA. |

## Próxima fase
**Pausa em 30/11, 18h28. Retomar pelo item 1.**
1. No Mac, conferir o Modo Chat (sem IA): fechar a tela se estiver aberta e abrir por `Abrir-Mac.command`; IA 2 em Modo Chat; importar `examples/pedido_exemplo.md`; anexar `examples/slogan.txt` em Entregas; Iniciar Conversa; colar `{"falhas": []}`. Esperado: aviso amarelo de resposta não aceita. Depois, Parar e `Ctrl + C`.
2. Passando, commit (sem o arquivo de revisão) e `git push`; conferir o CI nos 3 sistemas, inclusive o do `615638a` (o último confirmado é o do `93cd07b`, execução #21).
3. Na hora da release: gerar os pacotes (`python3 scripts/empacotar.py`; os de `dist/` ainda são anteriores à 0.4.0), apagar `REVISAO-V0.4.0-PARA-CLAUDE.md` (temporário, fora do git), criar a tag `v0.4.0` e publicar. Até lá, os links "latest" do README apontam para a release anterior.

Limpeza, se ainda existirem: `~/Desktop/teste-fora.txt` e `~/Desktop/meu-projeto/teste-vb/`.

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
