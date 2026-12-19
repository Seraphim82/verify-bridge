"""Segredos no conteudo: trocados no trecho de codigo, bloqueados no texto da entrega."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from verify_bridge.code_excerpts import (
    LANGUAGES,
    CodeExcerptRequest,
    find_secret,
    redact_secrets,
    strip_comments,
)
from verify_bridge.mcp_server import MCPServer
from verify_bridge.models import CreatorSubmission, VerifyBridgeError
from verify_bridge.sanitizer import SanitizerConfig, collect_and_sanitize

# Valor inventado, montado em partes para nao parecer chave de verdade.
FALSO = "FALSO" + "9f8e7d6c5b4a"
MD = "## Pedido inicial\nSomar\n\n## Criterios\n- A soma funciona\n"


class TestTrecho(unittest.TestCase):
    def test_valor_vira_removido(self) -> None:
        for codigo in (
            f'api_key = "{FALSO}"', f'password = "{FALSO}"', f'd = {{"token": "{FALSO}"}}',
            f'senha = "{FALSO}"', f'SENHA_BANCO = "{FALSO}"', f'chave_api = "{FALSO}"', f'chave_de_acesso = "{FALSO}"',
            f'segredo = "{FALSO}"', f"credencial = '{FALSO}'", f'password: str = "{FALSO}"',
            f'senha: Optional[str] = "{FALSO}"', f'password = ("{FALSO}")', f'senha = (\n    "{FALSO}"\n)',
            f'senha = b"{FALSO}"', f'senha = """{FALSO}"""', f'senha = """\n{FALSO}\n"""', f'if senha == "{FALSO}":',
            f'url = "postgres://loja:{FALSO}@banco/loja"', f'h = {{"Authorization": "Bearer {FALSO}"}}',
            f"const senha = `{FALSO}`;", f"'senha' => '{FALSO}',",
        ):
            with self.subTest(codigo=codigo.replace(FALSO, "...")):
                limpo = redact_secrets(codigo)
                self.assertNotIn(FALSO, limpo)
                self.assertIn("[removido]", limpo)
                self.assertEqual(limpo.count("\n"), codigo.count("\n"))

    def test_codigo_comum_nao_muda(self) -> None:
        for codigo in (
            "senha = input('Digite: ')", "token = proximo_token(texto)", 'senha = os.environ["SENHA"]',
            'secretaria = "Ana Paula"', 'url = "https://exemplo.com:8080/a"', 'url = f"postgres://{u}:{s}@{h}/loja"',
            'cabecalho = f"Bearer {token}"', 'token = f"{prefixo}-{numero}"', "if len(senha) >= 8 and tem_numero:",
            "sql = 'SELECT id FROM clientes WHERE nome = ?'", 'x = "Basic information about cats"',
        ):
            with self.subTest(codigo=codigo):
                self.assertEqual(redact_secrets(codigo), codigo)

    def test_valor_em_linha_diferente_do_nome(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp).resolve() / "a.py"
            arq.write_text(f'senha = (\n    "{FALSO}"\n)\n', encoding="utf-8")
            sub = CreatorSubmission(markdown_text=MD, base_dir=arq.parent, code_excerpts=(CodeExcerptRequest(arq, 2, 2, "E1"),))
            packet, audit = collect_and_sanitize(sub, SanitizerConfig())
        self.assertEqual(audit.rejected_files, ())
        self.assertNotIn(FALSO, packet.artifacts[0].text_excerpt)


class TestTextoMalformado(unittest.TestCase):
    def test_repeticao_longa_nao_trava_o_filtro(self) -> None:
        inicio = time.monotonic()
        for parte in ("senha_", "senha ", "senha: a ", 'senha = ("', "senha_a-", "://a:b", "Bearer ", "token\t"):
            redact_secrets(parte * 20_000)
            find_secret((parte * 20_000)[:32_768])
        find_secret("senha" + " " * 32_000)
        find_secret("senha" + "_a" * 16_000)
        strip_comments("def f(:\n    '''a'''\n" * 10_000, LANGUAGES[".py"])
        strip_comments("def f(: " + "'a' " * 50_000, LANGUAGES[".py"])
        self.assertLess(time.monotonic() - inicio, 20)


class TestDocstringComErroDeSintaxe(unittest.TestCase):
    def test_docstring_e_comentario_saem(self) -> None:
        for codigo in (
            'def f(:\n    """VAZA"""\n    return 1\n', 'def f(:\n    """VAZA\n    VAZA # x\n    """\n    return 1\n',
            "def f(:\n    '''VAZA'''  # VAZA\n    return 1\n", "def f(:\n    'VAZA'\n    return 1\n",
            'def f(:\n    r"""VAZA"""\n    return 1 # VAZA\n', 'def f(:\n    return 1\n"""VAZA nunca fecha\nVAZA\n',
        ):
            with self.subTest(codigo=codigo):
                linhas = strip_comments(codigo, LANGUAGES[".py"])
                self.assertNotIn("VAZA", "\n".join(linhas))
                self.assertIn("    return 1", "\n".join(linhas))
                self.assertEqual(len(linhas), codigo.count("\n") + 1)

    def test_texto_usado_pelo_codigo_fica(self) -> None:
        codigo = 'def f(:\n    x = "a # b"\n    y = """c\n# d"""\n    g(\'it\\\'s\')\n'
        self.assertEqual("\n".join(strip_comments(codigo, LANGUAGES[".py"])), codigo)


class TestEntregaEmTexto(unittest.TestCase):
    SECRETOS = (
        f'api_key = "{FALSO}"', f"senha: {FALSO}", f"Senha do painel: {FALSO}", f"**Senha:** {FALSO}",
        f"Chave de API: `{FALSO}`", f"TOKEN={FALSO}", f"postgres://loja:{FALSO}@banco/loja",
        f"Authorization: Bearer {FALSO}", "AKIA" + "FALSOFALSO123456", "-----BEGIN PRIVATE" + " KEY-----",
        '{"token": "' + FALSO + '"}',
    )
    COMUNS = (
        "A senha precisa ter no minimo 8 caracteres.", "Senha: minimo 8 caracteres", "Senha: enviada por e-mail",
        "Esqueceu a senha: suporte1@loja.com", "Senha: <sua-senha-1>", 'api_key = "[removido]"', "Secretaria: sala12b",
        "Chave Pix: 11122233344", "Chave de acesso: 35261212345678000190550010000000011000000017",
        "Token: https://exemplo.com/ajuda1", "jan | 1250", "Basic information about cats", "https://exemplo.com:8080/a@b",
    )

    def test_acha_segredo_e_diz_a_linha(self) -> None:
        for texto in self.SECRETOS:
            with self.subTest(texto=texto.replace(FALSO, "...")):
                achado = find_secret("linha um\n" + texto + "\n")
                self.assertIsNotNone(achado)
                self.assertEqual(achado[1], 2)

    def test_texto_comum_passa(self) -> None:
        for texto in self.COMUNS:
            with self.subTest(texto=texto):
                self.assertIsNone(find_secret(texto))

    def test_arquivo_e_texto_do_mcp_bloqueados_sem_mostrar_o_valor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp).resolve() / "relatorio.txt"
            arq.write_text(f"Relatorio\nSenha: {FALSO}\n", encoding="utf-8")
            for campo in ("deliverable_files", "reference_files"):
                sub = CreatorSubmission(markdown_text=MD, base_dir=arq.parent, **{campo: (arq,)})
                packet, audit = collect_and_sanitize(sub, SanitizerConfig())
                self.assertEqual(packet.artifacts, ())
                self.assertIn("linha 2", audit.rejected_files[0].reason)
                self.assertNotIn(FALSO, audit.rejected_files[0].reason)
        enviados = []

        class Verificadora:
            def verify(self, *args, **_kwargs):
                enviados.append(args)
                return "{}"

        mcp = MCPServer(verifier_factory=lambda *_a, **_k: ("fake", Verificadora()), status_checker=lambda **_k: [])
        with self.assertRaises(VerifyBridgeError) as erro:
            mcp._tool_verify_delivery({"request": "Escreva", "deliverable_text": f"Senha: {FALSO}"})
        self.assertIn("segredo", str(erro.exception))
        self.assertNotIn(FALSO, str(erro.exception))
        self.assertEqual(enviados, [])


if __name__ == "__main__":
    unittest.main()
