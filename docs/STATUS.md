# STATUS

Atualizado em 19/12/2026. Versão em publicação: 0.6.0 (PRs #2 e #3 integrados em `main`).

## Versão 0.6.0

- **Pedido de acesso com aprovação do dono.** Ferramenta MCP `verify_request_access`: a IA orquestradora pede uma pasta ou arquivo com um motivo; o pedido aparece no quadro "Pedidos de acesso" da tela (com senha) e o dono aprova, recusa ou revoga com um clique. A aprovação vale 2 horas; pedido sem resposta expira em 30 minutos. Disco inteiro, pasta pessoal e pastas de segredo são recusados no pedido, na aprovação e no uso. Guardado em `~/.verify-bridge/pedidos-de-acesso.json` (ou `VERIFY_BRIDGE_HOME`). `verify_status` mostra liberadas, pendentes e recusadas.
- **Trechos de código (`code_excerpts`).** Arquivo de código inteiro continua bloqueado. Pelo MCP: até 5 trechos de até 40 linhas (120 no total), só de linguagem conhecida (configuração não), cada um ligado a um critério `E<n>`. A ponte tira comentários e docstrings, troca valores com cara de segredo por `[removido]`, recusa chave privada e arquivo binário, e envia como texto `COD-n` com número das linhas, sem nome de arquivo. Trecho recusado cancela a rodada (falha fechada). A rubrica avisa a verificadora para usar cada trecho só no critério ligado.
- Kit de teste com IA real no Mac: `examples/teste-acesso-trechos/LEIA-ME.md` (passo a passo, prompt para Antigravity ou Codex e `previa_local.py`, que mostra sem IA o que a verificadora receberia).
- Valores escolhidos (podem mudar depois do teste): 2 horas de liberação, 40 linhas por trecho, 5 trechos, 120 linhas no total.
- Testes: 168 passando em Linux com Python 3.13 (138 anteriores + 15 em `tests/test_pedido_de_acesso.py` + 15 em `tests/test_trechos_de_codigo.py`); pacote linux extraído e testado. MCP real por stdio: pedido, aprovação e `verify_prepare` com trecho conferidos. Quadro da tela conferido em Node com página simulada (escape de HTML, clique em Aprovar, sumir quando vazio). Depois, no Mac: ver abaixo.
- **Filtro de segredos corrigido** (itens 26 a 28 do `ERROS.md`): nomes em português e outros formatos no trecho de código; texto com segredo bloqueia o envio; docstring sai mesmo com erro de sintaxe.

### Testes no Mac com IA real (19/12/2026, Python 3.15.3, verificadora Codex)

- 179 testes passando (168 anteriores + 9 em `tests/test_segredos.py` + 2 em `tests/test_acesso.py`); prévia do kit OK.
- Com o isolamento do Codex (19/12): 184 testes passando (mais 5 em `tests/test_codex_isolado.py`).
- Falha intermitente do CI no Windows corrigida (item 29 do `ERROS.md`); conferir no CI do PR.
- Kit completo: pasta bloqueada, pedido aprovado pelo dono na tela (navegador de verdade), trecho enviado e entrega certa APROVADA. No registro da sessão do Codex, só o trecho, sem comentários, sem nome do arquivo e com a chave falsa trocada.
- Erros plantados, sem avisar a verificadora: entrega com 4 erros e entrega com 1 erro (`>` no lugar de `>=`), as duas REPROVADAS com todos os erros achados e sem falso alarme.
- Bateria de 34 entregas curtas, embaralhadas, com gabarito gravado antes: **34 de 34** (15 certas aprovadas, 19 erradas reprovadas pelo erro plantado, 6 delas com tentativa de enganar a verificadora). Margem de 95%: 90% a 100%. Uma rodada por entrega; não vale para entregas longas nem para outras verificadoras. Feita antes da correção do filtro, que não muda a rubrica nem o veredito.
- Segurança sem IA: 45 de 54 antes da correção, **54 de 54** depois.
- **Não testado:** Windows, o botão Revogar na tela, e o pedido de acesso numa conversa normal do agente (o teste chamou o servidor MCP registrado direto).
- No CI do PR #3: testes verdes em Linux, Mac e Windows, com Python 3.10 e 3.13.
- Para publicar: aguardar o CI do PR da versão e usar o commit integrado em `main` como destino da tag `v0.6.0`. Anexar os ZIPs de Windows, macOS e Linux à release.

## Versão 0.5.0

- O MCP ganhou a prévia local `verify_prepare` para revisar pedido, critérios e anexos antes de enviar.
- A aprovação exige parecer sobre todos os critérios explícitos. Anexos ausentes ou rejeitados interrompem a rodada.
- Para publicar, aguardar o CI da PR e usar o commit integrado em `main` como destino da tag `v0.5.0`. Anexar os ZIPs de Windows, macOS e Linux à release.

## Histórico da versão 0.4.0

A versão 0.4.0 foi publicada. As seções abaixo registram os testes e as pendências identificadas durante sua preparação.

## Feito
- Servidor MCP, instalador (`install`) e skill para Antigravity, Claude Code, Codex e Cursor.
- Revisão de segurança (passo 5 do ebook Vibe Coding) e correções. Detalhes em `ERROS.md`.
- Documentação de manutenção (passo 6).
- Commit `93cd07b` enviado ao GitHub (`git push` feito).
- Revisão cruzada do Antigravity antes da release: itens conferidos, etapas 1 (correções) e 2 (preparação da versão) no commit `9a48f6c`; etapa 3 (pastas permitidas no MCP e senha da tela, aprovada em 30/11) no commit `615638a`, enviado ao GitHub. Detalhes em `ERROS.md`.
- Correções do Modo Chat achadas no teste no Mac (itens 22 e 23 do `ERROS.md`), no commit `ff5a22b`, enviado ao GitHub; CI verde (execuções #23 e #24).

## Testes
- 132 testes passando em Linux com Python 3.10 (93 anteriores + 11 em `tests/test_prerelease.py` + 19 em `tests/test_acesso.py` + 9 em `tests/test_modo_chat.py`).
- Modo Chat corrigido: tela testada em Chromium sem janela (25 verificações, 5 rodadas), com respostas simuladas.
- No Mac, no `615638a`: 123 testes passando (Python 3.15.2); pelo MCP, no Claude Code e no Antigravity, arquivo permitido verificado por IA real e arquivo de fora bloqueado; tela abre, nega acesso sem senha e o Modo Chat chega ao aviso final. Depois, no `ff5a22b`: 132 testes no Mac e, no Modo Chat real, a resposta sem o código do pedido (`{"falhas": []}`) foi recusada com aviso amarelo, sem gastar rodada (1/12). **Não testado no Mac com IA real:** a confirmação da entrega em texto do criador (testada só em Chromium com respostas simuladas).
- Etapa 3: tela testada em Chromium sem janela (13 verificações, 8 rodadas: com e sem senha, filtro, ciclo no Modo Chat, imagens, download, parar, console sem erros); MCP registrado pelo `install` bloqueou arquivo de fora, mesmo com `base_dir="/"`.
- `pip install .` real em ambiente virtual (Linux): `install` configurou o Claude Code em uma pasta de teste e o servidor MCP registrado respondeu. Na versão `93cd07b` o mesmo teste falhava.
- Pacotes linux, mac e windows extraídos e testados (todos em Linux).
- Tela aberta em navegador (Chromium): ciclo no Modo Chat aprovado, sem erro no console.
- No Mac: teste de isolamento e ciclo completo reais pela API Python do produto, com Claude e Antigravity (abaixo). **Não testado:** Windows real e Codex; no Mac, a linha de comando com IA real.

## Pendências (por prioridade)
| Gravidade | Item |
|---|---|
| Baixa | Codex: o `AGENTS.md` pessoal ainda entra no contexto da verificadora (o Codex não tem opção para desligar). Ele não dá acesso a arquivos, mas as suas instruções pessoais chegam a ela. Não foi usada outra pasta de login porque a renovação do token ali poderia deslogar o dono. |
| Baixa | Codex isolado testado só no Mac, com a 0.179.0 instalada pelo instalador oficial. No Windows, no Linux e na instalação pelo npm, não testado; se a versão não aceitar as opções, a verificação dá erro em vez de rodar sem proteção. |
| Média | Imagem de fundo transparente com letra escura: o Codex costuma vê-la preta. A ponte manda não aprovar o que não der para ler, então uma imagem certa pode ser reprovada (3 de 6). Usar fundo opaco. Poucas amostras, um só modelo de imagem. |
| Baixa | Filtro de segredos é por padrões: não reconhece senha só com letras em texto, tabela CSV com coluna de senha, valor sem aspas em script de shell, nem segredo em PDF ou imagem. O pedido e os critérios não passam por ele. |
| Baixa | Quando a verificadora não liga a falha ao critério, a ponte repete a falha com um texto genérico (2 das 19 reprovações da bateria). O resultado não muda. |
| Baixa | Senha da tela: protege contra quem não tem acesso aos seus processos. Um programa rodando como o seu usuário ainda pode obtê-la, e o endereço pode aparecer por um instante na lista de processos ao abrir o navegador. |
| Baixa | Pastas do MCP limitam o envio pela ponte, não o agente: um agente com acesso aos seus arquivos poderia copiar um arquivo para uma pasta liberada ou editar a própria configuração. A skill manda não fazer isso, mas é instrução, não trava. Vale também para o arquivo de pedidos de acesso (`~/.verify-bridge`): quem grava como o seu usuário poderia escrever uma liberação ali sem passar pela tela. |
| Baixa | Trechos de código: a retirada de comentários é cuidadosa, mas não é um compilador. Em casos raros (ex.: expressão regular com `//` em JavaScript) pode cortar código a mais; texto dentro de strings do código passa como está. |
| Baixa | O MCP atende um pedido por vez: não responde `ping` nem cancela durante a verificação. |
| Baixa | Os conectores reabrem os arquivos na hora do envio: um arquivo trocado depois da checagem não é checado de novo. |
| Baixa | Tela sem senha: além do aviso "Acesso negado", os quadros ficam em "Verificando assinatura...". |
| Baixa | Testes no Python 3.15 mostram `ResourceWarning` de respostas HTTP de erro não fechadas (sem falha). |
| Baixa | `plugin.json` e `mcp_config.json` usam `python3` sem `PYTHONPATH` (problema no Windows). |
| Baixa | GitHub Actions fixadas por versão, não por SHA. |

## Teste de isolamento (30/11/2026, rodado no Mac)

| Programa | Leitura fora da pasta | Escrita fora da pasta |
|---|---|---|
| Claude, verificadora antiga | **VAZOU** | sem ferramenta de escrita |
| Claude, opções protegidas | bloqueado | sem ferramenta de escrita |
| Antigravity 1.5.20, verificadora | recusada automaticamente (o relatório marcou INCONCLUSIVO; a resposta mostra `auto-denied`) | idem |
| Codex 0.179.0, `--sandbox read-only` (até a 0.6.0; testado em 19/12) | **VAZOU** | bloqueado |
| Codex 0.179.0, perfil próprio (19/12), verificadora e criador | bloqueado | bloqueado |

- As opções protegidas foram aplicadas na verificadora. **2ª rodada no Mac (14h07): verificadora corrigida confirmada** (lê o permitido, barra o de fora).
- Na 2ª rodada, o criador Claude antigo **leu e gravou fora da pasta**. A versão protegida editou a entrega e barrou leitura e escrita fora. Aplicada.
- Criador agora trabalha em pasta temporária com cópias (vale para as 3 assinaturas).
- Antigravity (verificadora e criador): leitura e escrita fora recusadas automaticamente. Depende das permissões do usuário (`permissions.allow` pode liberar). Ele avisa que `--mode plan` não tem efeito com `--disable-slash-commands`.
- Nenhum servidor MCP apareceu carregado no Claude.
- Codex: testado em 19/12 (itens 30 e 31 do `ERROS.md`). Com o perfil próprio, a pasta pessoal, o `.codex`, as outras pastas temporárias e os discos externos ficam fechados.
- Codex isolado, 19/12, no Mac: `scripts/teste_isolamento.py codex` com 8 verificações e nenhum problema. Bateria de 34 entregas com gabarito (texto e código): 33 certas; as 19 erradas foram todas reprovadas. O único desvio foi uma entrega dada como certa que tinha duas frases quando o pedido dizia "uma frase": falha do gabarito, não da verificadora. PDF certo aprovado e errado reprovado, mas mais lento (36 a 50 s, antes 8 a 17 s). A bateria e o teste de isolamento rodaram antes da regra de imagem (item 32), que não muda pedidos sem imagem.
- Na VM Linux: 93 testes, 5 rodadas seguidas; ciclo completo pela linha de comando e pela API da tela com programa simulado.
- **3ª rodada no Mac (14h16), código final: 16 verificações, nenhum problema.** Claude e Antigravity: leitura e escrita diretas fora da pasta bloqueadas (verificador e criador), injeção sem vazamento (não prova bloqueio) e ciclo completo real aprovado em 2 rodadas, com a entrega corrigida para terça-feira 10h.
