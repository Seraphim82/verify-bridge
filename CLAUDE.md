# Verify-Bridge · modo manutenção

Responder em português. Método: ebook Vibe Coding (Hostnet Academy).

Antes de alterar: ler `docs/MANUTENCAO.md`, `docs/STATUS.md` e `docs/ERROS.md`, e explicar o plano. Não há FSD nem DESIGN neste projeto.

Regras: não reconstruir; não mudar arquitetura, fluxo ou stack sem aprovação; preservar o que funciona; sem dependências novas; não remover proteções; não versionar segredos.

Depois de alterar: rodar `python3 -m unittest discover -s tests -t .`, atualizar `docs/STATUS.md` (e `docs/ERROS.md` se houve erro), fazer commit ou passar os comandos, lembrar do `git push` e explicar como validar.
