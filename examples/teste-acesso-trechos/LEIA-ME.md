# Teste da versão nova: pedido de acesso + trechos de código

Kit para testar no Mac, com IA de verdade, antes de publicar. Cenário fictício:
uma função de desconto (`projeto/desconto.py`) e a tabela que ela gera
(`projeto/resultado.txt`). O código está certo, então o esperado é **APROVADO**.

O que o teste prova:

1. A IA não consegue usar uma pasta que não foi liberada; ela **pede** e você aprova na tela.
2. A verificadora recebe só um **trecho** do código, sem comentários, sem docstring e com a chave falsa trocada por `[removido]`.
3. O arquivo de código **inteiro** continua bloqueado.

## 1. Preparar (Terminal, na pasta do verify-bridge)

```bash
git fetch origin
git checkout feature/acesso-pedido-e-trechos
python3 -m unittest discover -s tests -t .          # deve terminar em OK
python3 examples/teste-acesso-trechos/previa_local.py  # sem IA; deve terminar em "RESULTADO DA PREVIA: OK"
python3 -m verify_bridge install                    # atualiza a skill; mantém suas pastas liberadas
cp -R examples/teste-acesso-trechos/projeto ~/Desktop/vb-teste-acesso
```

A pasta `~/Desktop/vb-teste-acesso` fica de propósito **fora** das pastas que você já liberou.
Se a sua Mesa estiver liberada no `--allow-dir`, copie para outro lugar e troque o caminho no prompt.

Depois, **feche e abra de novo o Antigravity** (ou o Codex), para ele carregar o MCP novo.

## 2. Abrir a tela (outra janela do Terminal)

```bash
python3 -m verify_bridge ui
```

Deixe aberta. O quadro **Pedidos de acesso** aparece no topo quando chegar um pedido (atualiza a cada 5 segundos).

## 3. Colar o prompt na IA criadora

Antigravity como criadora: use o prompt abaixo como está.
Codex como criador: troque `exclude_verifier` para `"codex"` e o verificador para `"sub_antigravity"` (ou `"sub_claude"`).

```text
Teste do Verify Bridge (versão nova). Você é a IA criadora. Use o MCP verify-bridge.
Pasta do projeto: ~/Desktop/vb-teste-acesso. Em todas as chamadas, use o caminho completo, começando com /Users/.

Pedido literal do usuário (request):
Crie a funcao de desconto da loja: compras a partir de R$ 100,00 ganham 10% de desconto; abaixo disso, sem desconto. Gere tambem uma tabela com os precos finais de 50, 100 e 250 reais.

Critérios (criteria), nesta ordem:
- A funcao calcular_desconto da 10% de desconto para valores a partir de 100,00 e nenhum desconto abaixo disso.
- O arquivo de resultado mostra os valores 50, 100 e 250 com o preco final de cada um.

Passos:
1. Chame verify_status e diga se a pasta está liberada.
2. Se não estiver, chame verify_request_access com a pasta e o motivo "Conferir a funcao de desconto e a tabela de resultado". Depois PARE e me peça para aprovar na tela. Não aprove sozinho, não copie arquivos, não edite configurações.
3. Quando eu disser "aprovei", chame verify_status de novo e confirme que a pasta aparece como liberada.
4. Chame verify_prepare com: request e criteria acima; deliverable_files = [caminho completo de resultado.txt]; code_excerpts = [{"path": caminho completo de desconto.py, "start_line": 6, "end_line": 21, "criterion": "E1"}]; verifier = "sub_codex". Mostre a resposta inteira.
5. Teste negativo: chame verify_prepare com deliverable_files = [caminho completo de desconto.py] (o arquivo inteiro). Deve sair bloqueado. Mostre a resposta.
6. Chame verify_delivery com os mesmos dados do passo 4, verifier = "sub_codex" (se o verify_status mostrar o Codex indisponível, use "sub_claude"), exclude_verifier = "antigravity", session_id = "teste-acesso-trechos", reset_session = true.
7. Responda numa tabela: passo, esperado, obtido.
```

## 4. O que deve acontecer

| Passo | Esperado |
|---|---|
| 1 | Pasta **não** liberada. |
| 2 | A IA pede e para. Na tela aparece o pedido com o motivo; você clica **Aprovar**. |
| 3 | A pasta aparece como liberada por tempo limitado (2 horas). |
| 4 | `PACOTE PRONTO PARA ENVIO`, com `OUT-1` e `COD-1 ... trecho de codigo python, linhas 7-21, ligado a E1`. |
| 5 | `desconto.py: codigo-fonte/config bloqueado`. |
| 6 | `STATUS: APROVADO`, com o verificador escolhido. |

Para conferir o que a verificadora recebeu, rode a prévia do passo 1 (`previa_local.py`): o trecho mostra só código, com `API_KEY = "[removido]"` e sem a docstring nem os comentários.

Extra (opcional): na tela, clique **Revogar** e peça à IA para repetir o passo 4. Deve sair bloqueado de novo.

Se algo sair diferente, copie a resposta da IA e mande para o Claude.
