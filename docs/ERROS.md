# ERROS (sintoma, correção, como evitar)

Testes de regressão: `tests/test_hardening.py`.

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

## Como evitar
- Na dúvida, reprovar ou dar erro. Nunca aprovar por omissão.
- Testar o caminho de erro e de ataque, não só o caminho feliz.
- Escrever o teste que falha antes de corrigir.

- Pasta temporária não é isolamento. Conferir no programa real, com arquivo falso fora da pasta (`scripts/teste_isolamento.py`).

## Mudanças de comportamento
- O criador por assinatura não altera mais os arquivos direto na sua pasta: arquivos novos que ele criar são descartados, e se falhar ou for parado no meio, as entregas ficam como estavam.
- O criador pela assinatura Claude também exige a versão nova.
- A verificação pela assinatura Claude exige Claude Code 2.1.248 ou mais novo. Versão antiga dá erro pedindo `claude update`; a ponte não tenta de novo sem a proteção.
- Verificar sem entrega agora dá erro (7 testes antigos ganharam uma entrega; o que eles conferem não mudou).
- OpenRouter e similares com chave do ambiente: definir `VERIFY_BRIDGE_ALLOWED_HOSTS`. Na tela, digitar a chave também funciona. A linha de comando não mudou.
- Provedor local via MCP ou tela não recebe a chave do ambiente.
