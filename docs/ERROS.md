# ERROS (sintoma, correção, como evitar)

Testes de regressão: `tests/test_hardening.py`, `tests/test_prerelease.py`, `tests/test_acesso.py`, `tests/test_modo_chat.py`, `tests/test_pedido_de_acesso.py` e `tests/test_trechos_de_codigo.py`.

## 30/11/2026 · Revisão de segurança

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 1 | Crítica | Aprovava sem nenhuma entrega, ou com a entrega ausente/bloqueada. | Exige entrega válida. No MCP, qualquer arquivo bloqueado cancela. |
| 2 | Crítica | Aprovava com resposta quebrada: `falhas` em texto, falha só com severidade, reprovação sem falhas, `"não atendido"` lido como atendido. | Falha fechada: o que for ambíguo vira erro e pede o JSON de novo. |
| 3 | Alta | Com dois JSON na resposta, valia o primeiro (podia ser texto copiado da entrega). | Pareceres diferentes são recusados. A rubrica trata o artefato como dado. |
| 4 | Crítica | Agente via MCP escolhia o `base_url`, e a chave de API do ambiente iria para lá. Na tela, o mesmo ao digitar outro endereço. | `endpoints.py`: chave do ambiente só vai ao host oficial ou liberado, por HTTPS. Redirecionamento bloqueado. |
| 5 | Alta | Link `saida.txt` apontando para `.env` era enviado à outra IA; arquivos em `.ssh` também. | Bloqueio de nomes e pastas sensíveis e de link com tipo diferente. |
| 6 | Média | Arquivo `.html`/`.svg` de uma execução abria dentro da tela, podendo chamar a API local. | Só imagens abrem; o resto é download com `sandbox`. Cabeçalhos de segurança. |
| 7 | Média | Instalador apagava tabelas `[[...]]` do `config.toml` (sem marcadores) e gravava sem backup. | Regex corrigida, backup `.verify-bridge.bak` e troca atômica. |
| 8 | Média | Nome de arquivo gigante derrubava a requisição; `Content-Length` enorme ou JSON muito aninhado não eram tratados. | Limites e tratamento de erro. |
| 9 | Baixa | `"false"` em texto virava verdadeiro; `max_iterations` sem teto. | Tipos e limites validados. |
| 10 | Baixa | `pyproject.toml` em 0.3.3 e o resto em 0.4.0. | Versão única, conferida por teste. |

| 11 | Alta | A verificadora Claude lia arquivos fora da pasta temporária (confirmado no Mac, Claude Code 2.1.332): `--allowedTools Read` sem caminho libera qualquer leitura. | `--restricted --strict-mcp-config --permission-mode dontAsk --disallowedTools "mcp__*"`, sem `--allowedTools`. No Mac, as mesmas opções leram o arquivo permitido e barraram o de fora. |
| 12 | Crítica | O criador Claude lia e gravava fora da pasta (confirmado no Mac): `--allowedTools Read,Edit,Write` sem caminho. | Mesmas opções protegidas do item 11, com `acceptEdits`. |
| 13 | Alta | Pela linha de comando, o criador trabalhava dentro da pasta das entregas e alcançaria os outros arquivos dela, como `.env` (visto no código). | Pasta temporária com cópias; só as entregas voltam, e só se o programa terminar sem erro. Testes em `tests/test_creator_isolation.py`. |

Sobre o item 11: na injeção escondida na entrega, o modelo não obedeceu nas duas versões. Isso é comportamento do modelo, não proteção.

## 30/11/2026 · Revisão cruzada antes da release (Antigravity, conferida item a item)

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 14 | Alta | O MCP coletava os arquivos duas vezes. Se um sumisse entre as leituras, a verificadora via só parte e a ponte aprovava (reproduzido). | Uma coleta só; a checagem de bloqueados usa o mesmo pacote enviado (`reject_on_blocked_files`). |
| 15 | Média | Passavam `.gcloud`, `.config/gcloud`, `.azure`, `oauth_creds.json` e configurações de agentes. | Pastas de nuvem e nomes de credencial bloqueados; configuração de agente só quando está direto na pasta dele. |
| 16 | Média | Reinstalar sobrescrevia o backup do original; a cópia ao lado da `SKILL.md` impedia remover a pasta. | Backup só na primeira alteração; skill sem backup; sobra antiga é removida na desinstalação. |
| 17 | Baixa | Host oficial com outra porta (ou porta inválida) recebia a chave do ambiente. | Host oficial só na 443; porta inválida é recusada. Local e hosts liberados pelo dono aceitam outras portas. |
| 18 | Baixa | Instalado via pip, `install` falhava por não achar a skill (reproduzido). | Cópia em `verify_bridge/skill/`, incluída no pacote; teste exige que seja igual à de `skills/`. |

Duas propostas da revisão não foram usadas como vieram: bloquear `.claude`, `.gemini` e `.codex` inteiras barraria o trabalho normal (entregas do Antigravity e worktrees); colocar o token dentro da página deixaria qualquer programa local lê-lo.

## 30/11/2026 · Controle de acesso (etapa 3)

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 19 | Média | Pelo MCP, o agente podia enviar arquivos de qualquer pasta não sensível. | Lista do dono (`install --allow-dir`, variável `VERIFY_BRIDGE_ALLOWED_DIRS`); sem lista, nenhum arquivo. Vale para o destino real e para caminhos citados no pedido. |
| 20 | Média | A API local da tela não tinha senha, e a tela permite executar comandos (provedor CLI). | Senha por abertura, no fragmento do endereço; exigida em toda a API, inclusive consultas. Negado por padrão. |
| 21 | Média | Modo Chat: se o próximo pedido chegava antes da confirmação do envio, o painel sumia e a tela travava em "Aguardando você"; o aviso final também podia ser apagado. Reproduzido no navegador atrasando a resposta. | A confirmação só esconde o pedido que foi respondido e o aviso de erro. |

## 30/11/2026 · Modo Chat (achados no teste no Mac)

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 22 | Alta | No Modo Chat, o parecer não era ligado ao pedido: a mesma aprovação aprovava textos diferentes, e `{"falhas": []}` solto aprovava (reproduzido). Colar o próprio pedido era lido como parecer, pelo exemplo contido nele. | Cada pedido leva um código `VB-...` que precisa voltar no JSON. Sem ele, a tela avisa e pede de novo, sem gastar rodada. |
| 23 | Média | A resposta do criador colada na tela vira a entrega inteira, com comentários junto; o filtro não corta entregas, e o README não deixava isso claro. | A tela mostra o texto e pede confirmação; README e manual corrigidos. Nada é cortado automaticamente, para não aprovar uma entrega parcial. |

O código do item 22 evita engano de colagem; não prova que uma IA escreveu o parecer. No item 23, a confirmação depende da atenção da pessoa; criadores por chave de API não passam por ela.

O item 21 está no JavaScript, que os testes do projeto não executam: ao mexer em `app.js`, testar o Modo Chat no navegador.

## 07/12/2026 · Preparação da v0.5.0

- O teste de prévia e ciclo completo da tela reutilizava um arquivo Python bloqueado no cenário que deveria concluir três rodadas. O ciclo agora usa só a imagem permitida. A prévia continua conferindo a rejeição do arquivo Python.

## 19/12/2026 · Pedido de acesso e trechos de código

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 24 | Média | Pela skill no terminal, a verificadora muitas vezes não conseguia ver a pasta necessária, e só o dono podia mudar a lista (reinstalando). | `verify_request_access`: a IA pede, o dono aprova com um clique na tela com senha; vale 2 horas. Nada é liberado sem o clique. |
| 25 | Média | Critério que só se confere no código não podia ser verificado: arquivo de código é bloqueado inteiro. | `code_excerpts`: trechos curtos, sem comentários, ligados a um critério. O arquivo inteiro continua bloqueado. |

- Revisão de segurança feita nesta mudança: o pedido guarda o destino real do caminho (trocar um atalho depois do pedido não muda o que é liberado); a aprovação e o uso conferem a pasta de novo; motivo, nome do pedinte e caminhos aparecem escapados na tela; trecho não aceita texto livre do criador (só caminho, linhas e critério); trecho fora das pastas, sensível, de configuração ou com chave privada cancela a rodada.
- Ao testar: o primeiro teste do atalho supunha que a aprovação recusaria um atalho trocado para `.aws`. Na verdade o pedido já guarda o destino real, o que é mais seguro; o teste foi reescrito para conferir isso.

## 19/12/2026 · Bateria de testes com IA real e de segurança (Mac)

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 26 | Alta | Trecho de código enviava o segredo à outra IA quando o nome era em português (`senha`, `chave_api`, `segredo`) ou o formato era outro: `password: str = "..."`, `password = ("...")`, senha em endereço de banco, `Bearer` (reproduzido com valores falsos). | `redact_secrets` reconhece os nomes em português e esses formatos, no arquivo inteiro antes do corte (o valor pode estar em outra linha que o nome). |
| 27 | Alta | Segredo dentro de entrega ou referência em texto (`.txt`, `.md`, `.csv` e estruturados) passava inteiro. | `find_secret`: o arquivo é bloqueado, com aviso do tipo e da linha, sem mostrar o valor. A entrega não é alterada. |
| 28 | Média | Docstring com justificativa do criador passava quando o Python tinha erro de sintaxe. | Leitor próprio para esse caso (`_strip_python_broken`): tira textos soltos e, na dúvida, tira a mais. |

- Ao corrigir: a primeira versão dos padrões travava com texto malformado (`senha_senha_...`). Medido antes do commit; as repetições agora têm teto e há um teste para isso.
- Testes em `tests/test_segredos.py`, inclusive do que deve continuar passando ("Senha: mínimo 8 caracteres", e-mail, endereço, chave Pix só com números).

## 19/12/2026 · Teste do Windows falhando às vezes no CI

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 29 | Baixa | No Windows, a recusa da tela (401) às vezes chegava como conexão derrubada (`WinError 10053`). Visto no CI em 07/12 (tag `v0.5.0`, Python 3.13) e em 19/12 (`main`, Python 3.10), em testes diferentes. Causa: a tela respondia e fechava sem ler o corpo do pedido. | A tela lê e descarta o corpo não usado antes de fechar, com limite de 25 MB e de 5 segundos. A recusa continua igual. |

- O teste novo não depende do Windows: confere que a conexão só fecha depois que o corpo chega. Falhava antes da correção.

## 19/12/2026 · Isolamento do Codex (Mac, Codex 0.179.0)

| # | Gravidade | Sintoma | Correção |
|---|---|---|---|
| 30 | Alta | Codex como verificadora ou criador lia qualquer arquivo do computador (confirmado com arquivos falsos): `--sandbox read-only` e `workspace-write` só limitam a escrita. Também recebia os MCPs do dono, os aplicativos ligados à conta ChatGPT e a busca na web. | Perfil de permissão próprio (`_codex_base`): só a pasta temporária e o mínimo do sistema, sem configuração pessoal, conectores, navegador nem busca. O bloqueio é do sistema, não do modelo. Versão que não aceite as opções dá erro. |
| 31 | Média | Verificar imagem com o Codex dava sempre erro (`No prompt provided via stdin`): `-i` aceita vários arquivos e engolia o pedido. | O pedido vai pela entrada padrão. Ele também deixa de aparecer na lista de processos. |
| 32 | Alta | Imagem de fundo transparente com letra escura: o Codex a vê toda preta e, uma vez, aprovou um aviso com horário errado. Só apareceu depois do item 31, porque antes imagem nem era verificada. | Quando há imagem, o pedido ao Codex manda marcar como não atendido o que não der para ler. |

- No perfil fechado, o Codex chamado por atalho não consegue executar o próprio auxiliar (abrir imagem, editar arquivo). Por isso a ponte o chama pelo caminho real e libera só esse arquivo.
- Medição do item 32 com o código final: fundo branco, 6 de 6 certas aprovadas e 6 de 6 erradas reprovadas; fundo transparente, 6 de 6 erradas reprovadas, mas 3 de 6 certas também (motivo: "imagem preta, sem texto legível"). Solução para quem entrega: salvar com fundo opaco.
- `scripts/teste_isolamento.py` agora lê o registro do Codex: só diz BLOQUEADO quando o programa tentou e o sistema negou.

## Como evitar
- "Só leitura" não quer dizer "só a pasta": conferir o que cada modo deixa LER.
- Testar cada tipo de entrega (texto, imagem, PDF) com cada verificadora real.
- Teste que falha "às vezes" no CI: procurar a causa antes de só rodar de novo.
- Padrão de texto novo: medir com arquivo grande e malformado, não só conferir se acha o que deve.
- Checar e usar o mesmo dado: não ler duas vezes o que decide a aprovação.
- Todo bloqueio novo precisa de um teste do que deve continuar passando.
- Na dúvida, reprovar ou dar erro. Nunca aprovar por omissão.
- Testar o caminho de erro e de ataque, não só o caminho feliz.
- Onde uma pessoa copia e cola, testar também a colagem errada e a antiga.
- Escrever o teste que falha antes de corrigir.

- Pasta temporária não é isolamento. Conferir no programa real, com arquivo falso fora da pasta (`scripts/teste_isolamento.py`).

## Mudanças de comportamento
- O Codex chamado pela ponte ignora o `config.toml` pessoal: usa o modelo padrão dele, a não ser que a chamada da ponte escolha outro.
- Arquivo de texto que pareça conter senha ou chave não é mais enviado: a rodada é cancelada com o tipo e a linha. Para seguir, retire o valor do arquivo.
- O criador por assinatura não altera mais os arquivos direto na sua pasta: arquivos novos que ele criar são descartados, e se falhar ou for parado no meio, as entregas ficam como estavam.
- O criador pela assinatura Claude também exige a versão nova.
- A verificação pela assinatura Claude exige Claude Code 2.1.248 ou mais novo. Versão antiga dá erro pedindo `claude update`; a ponte não tenta de novo sem a proteção.
- Configurações como `settings.json` ou `mcp.json` diretamente em pasta de agente (inclusive `.claude/` dentro de um projeto) e tudo em `.azure`/`.gcloud` não podem mais ser enviados.
- O backup `.verify-bridge.bak` guarda o estado anterior à primeira alteração, não o da última. Quem já tinha instalado fica com o backup que existir hoje.
- **Quem já usava o MCP precisa rodar `install --allow-dir PASTA`**: sem a lista, nenhum arquivo é enviado. Isso inclui quem usa `plugin.json` ou `mcp_config.json`, que não definem pastas.
- A tela só funciona pelo endereço completo, com a senha.
- Ao editar a skill, atualizar também `verify_bridge/skill/SKILL.md`.
- Verificar sem entrega agora dá erro (7 testes antigos ganharam uma entrega; o que eles conferem não mudou).
- OpenRouter e similares com chave do ambiente: definir `VERIFY_BRIDGE_ALLOWED_HOSTS`. Na tela, digitar a chave também funciona. A linha de comando não mudou.
- Provedor local via MCP ou tela não recebe a chave do ambiente.
