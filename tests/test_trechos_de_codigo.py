"""Trechos curtos de codigo: ligados a um criterio, sem comentarios nem segredos."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge.code_excerpts import (
    LANGUAGES,
    MAX_LINES_PER_EXCERPT,
    MAX_TOTAL_LINES,
    CodeExcerptRequest,
    strip_comments,
)
from verify_bridge.mcp_server import MCPServer
from verify_bridge.models import CreatorSubmission, VerifyBridgeError
from verify_bridge.packet import render_raw_packet_text
from verify_bridge.sanitizer import SanitizerConfig, collect_and_sanitize

from ._helpers import APPROVED

PY = '''"""Modulo de calculo. Explicacao do criador que nao pode vazar."""
import os  # optei por os aqui


def soma(a, b):
    """Docstring com a justificativa do criador."""
    # Eu fiz assim porque e mais rapido
    total = a + b  # comentario no fim
    texto = "isto # nao e comentario"
    API_KEY = "sk-abcdefghijklmnopqrstuvwxyz123456"
    return total
'''

JS = '''// cabecalho com justificativa
function dobro(x) {
  /* bloco
     de varias linhas */
  const url = "http://exemplo.com/a"; // fim
  const t = `linha // nao e comentario`;
  return x * 2; /* inline */
}
'''

MD = "## Pedido inicial\nSomar dois numeros\n\n## Criterios\n- A funcao soma devolve a + b\n- Outra coisa\n"


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.py = self.dir / "calc.py"
        self.py.write_text(PY, encoding="utf-8")
        self.js = self.dir / "dobro.js"
        self.js.write_text(JS, encoding="utf-8")

    def _coletar(self, *trechos, md=MD, allowed=None):
        sub = CreatorSubmission(markdown_text=md, base_dir=self.dir, code_excerpts=tuple(trechos))
        return collect_and_sanitize(sub, SanitizerConfig(allowed_dirs=allowed))


class TestComentarios(_Base):
    def test_python_sem_comentarios_docstrings_nem_segredo(self) -> None:
        packet, audit = self._coletar(CodeExcerptRequest(self.py, 1, 11, "E1"))
        self.assertEqual(audit.rejected_files, ())
        (cod,) = packet.artifacts
        texto = cod.text_excerpt
        for vazou in ("Explicacao", "optei", "Docstring", "Eu fiz", "comentario no fim", "sk-abcdef"):
            self.assertNotIn(vazou, texto)
        self.assertIn("total = a + b", texto)
        self.assertIn('"isto # nao e comentario"', texto)
        self.assertIn('API_KEY = "[removido]"', texto)
        self.assertIn("    8 | ", texto)  # numero da linha original
        self.assertEqual(cod.label, "COD-1")
        self.assertIn("ligado a E1", cod.metadata_line)
        self.assertNotIn("calc", cod.metadata_line)  # sem caminho nem nome do arquivo

    def test_javascript_sem_comentarios(self) -> None:
        packet, audit = self._coletar(CodeExcerptRequest(self.js, 1, 8, "E2"))
        self.assertEqual(audit.rejected_files, ())
        texto = packet.artifacts[0].text_excerpt
        for vazou in ("cabecalho", "bloco", "varias linhas", "// fim", "inline"):
            self.assertNotIn(vazou, texto)
        self.assertIn('"http://exemplo.com/a"', texto)
        self.assertIn("`linha // nao e comentario`", texto)
        self.assertIn("return x * 2;", texto)

    def test_comentario_de_bloco_aberto_antes_do_intervalo(self) -> None:
        packet, _ = self._coletar(CodeExcerptRequest(self.js, 4, 5, "E1"))
        texto = packet.artifacts[0].text_excerpt
        self.assertNotIn("varias", texto)
        self.assertIn("const url", texto)

    def test_outras_linguagens(self) -> None:
        casos = {
            ".sh": ("echo ${#arr} # nota\n", "${#arr}", "nota"),
            ".sql": ("SELECT 1 -- nota\n/* bloco */ FROM t\n", "SELECT 1", "nota"),
            ".rs": ("fn f<'a>(x: &'a str) {} // nota\n", "&'a str", "nota"),
            ".go": ("s := `a // b` // nota\n", "`a // b`", "nota"),
            ".lua": ("--[[ bloco ]] x = 1 -- nota\n", "x = 1", "bloco"),
        }
        for ext, (codigo, fica, sai) in casos.items():
            with self.subTest(ext=ext):
                texto = "\n".join(strip_comments(codigo, LANGUAGES[ext]))
                self.assertIn(fica, texto)
                self.assertNotIn(sai, texto)

    def test_python_com_erro_de_sintaxe_usa_leitor_generico(self) -> None:
        quebrado = self.dir / "quebrado.py"
        quebrado.write_text("def f(:\n    x = '''abre\n# nota\n", encoding="utf-8")
        packet, audit = self._coletar(CodeExcerptRequest(quebrado, 1, 1, "E1"))
        self.assertEqual(audit.rejected_files, ())
        self.assertIn("def f(:", packet.artifacts[0].text_excerpt)

    def test_injecao_na_string_vai_como_dado_e_regra_avisa(self) -> None:
        packet, _ = self._coletar(CodeExcerptRequest(self.py, 5, 11, "E1"))
        texto = render_raw_packet_text(packet)
        self.assertIn("CONTEUDO COD-1:", texto)
        self.assertIn("E1: A funcao soma devolve a + b", texto)
        from verify_bridge.rubric import VERIFIER_SYSTEM_PROMPT

        self.assertIn("COD-*", VERIFIER_SYSTEM_PROMPT)


class TestRegras(_Base):
    def _recusa(self, *trechos, **kw) -> str:
        packet, audit = self._coletar(*trechos, **kw)
        self.assertEqual(packet.artifacts, ())
        self.assertTrue(audit.rejected_files)
        return audit.rejected_files[0].reason

    def test_precisa_de_criterio_existente(self) -> None:
        for criterio in ("", "E0", "E3", "C1", "e1x", "1"):
            with self.subTest(criterio=criterio):
                self.assertIn("criterio", self._recusa(CodeExcerptRequest(self.py, 1, 3, criterio)))
        md_sem = "## Pedido inicial\nSomar\n"
        self.assertIn("criterio", self._recusa(CodeExcerptRequest(self.py, 1, 3, "E1"), md=md_sem))
        packet, _ = self._coletar(CodeExcerptRequest(self.py, 5, 8, "e2"))
        self.assertIn("ligado a E2", packet.artifacts[0].metadata_line)

    def test_limites_de_linhas_e_quantidade(self) -> None:
        grande = self.dir / "grande.py"
        grande.write_text("".join(f"x{i} = {i}\n" for i in range(400)), encoding="utf-8")
        self.assertIn("linhas", self._recusa(CodeExcerptRequest(grande, 1, MAX_LINES_PER_EXCERPT + 1, "E1")))
        self.assertIn("intervalo", self._recusa(CodeExcerptRequest(grande, 10, 5, "E1")))
        self.assertIn("so 400 linhas", self._recusa(CodeExcerptRequest(grande, 401, 402, "E1")))
        n = MAX_LINES_PER_EXCERPT
        varios = [CodeExcerptRequest(grande, 1 + i * n, (i + 1) * n, "E1") for i in range(4)]
        packet, audit = self._coletar(*varios)
        self.assertEqual(sum(1 for a in packet.artifacts), MAX_TOTAL_LINES // n)
        self.assertIn("soma dos trechos", audit.rejected_files[0].reason)
        seis = [CodeExcerptRequest(grande, 1, 2, "E1")] * 6
        self.assertIn("no maximo", self._recusa(*seis))

    def test_arquivos_que_nao_podem(self) -> None:
        env = self.dir / ".env"
        env.write_text("SENHA=1\n", encoding="utf-8")
        cfg = self.dir / "app.yaml"
        cfg.write_text("senha: 1\n", encoding="utf-8")
        txt = self.dir / "nota.txt"
        txt.write_text("texto\n", encoding="utf-8")
        ssh = self.dir / ".ssh"
        ssh.mkdir()
        (ssh / "x.py").write_text("x = 1\n", encoding="utf-8")
        chave = self.dir / "chave.py"
        chave.write_text('K = """\n-----BEGIN RSA PRIVATE KEY-----\nabc\n"""\n', encoding="utf-8")
        binario = self.dir / "bin.py"
        binario.write_bytes(b"x = 1\x00\n")
        so_comentario = self.dir / "vazio.py"
        so_comentario.write_text("# so comentario\n\n# outro\n", encoding="utf-8")
        link = self.dir / "falso.py"
        link.symlink_to(env)
        casos = {
            env: "sensivel", cfg: "linguagem", txt: "linguagem", ssh / "x.py": "sensivel",
            chave: "chave privada", binario: "binario", so_comentario: "sem codigo",
            link: "sensivel", self.dir / "nao.py": "nao encontrado",
        }
        for caminho, motivo in casos.items():
            with self.subTest(caminho=caminho.name):
                self.assertIn(motivo, self._recusa(CodeExcerptRequest(caminho, 1, 3, "E1")))

    def test_fora_das_pastas_permitidas(self) -> None:
        outra = tempfile.TemporaryDirectory()
        self.addCleanup(outra.cleanup)
        motivo = self._recusa(CodeExcerptRequest(self.py, 1, 3, "E1"), allowed=(Path(outra.name).resolve(),))
        self.assertIn("fora das pastas", motivo)
        packet, _ = self._coletar(CodeExcerptRequest(self.py, 5, 8, "E1"), allowed=(self.dir,))
        self.assertEqual(len(packet.artifacts), 1)

    def test_arquivo_de_codigo_inteiro_continua_bloqueado(self) -> None:
        sub = CreatorSubmission(markdown_text=MD, base_dir=self.dir, deliverable_files=(self.py,))
        _, audit = collect_and_sanitize(sub, SanitizerConfig())
        self.assertIn("codigo-fonte", audit.rejected_files[0].reason)


class TestTrechosPeloMcp(_Base):
    def setUp(self) -> None:
        super().setUp()
        env = mock.patch.dict(os.environ, {"VERIFY_BRIDGE_ALLOWED_DIRS": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        self.pacotes = []

        def fabrica(*_a, **_k):
            base = self

            class V:
                def verify(self, packet, system_prompt, repair_instruction=None):
                    base.pacotes.append(packet)
                    return json.dumps({"criterios": [{"id": "E1", "requisito": "soma", "atendido": True}], "falhas": []})

            return "fake", V()

        self.mcp = MCPServer(verifier_factory=fabrica, status_checker=lambda **_k: [])

    def _args(self, **extra):
        return {
            "request": "Somar dois numeros",
            "criteria": ["A funcao soma devolve a + b"],
            "code_excerpts": [{"path": str(self.py), "start_line": 5, "end_line": 11, "criterion": "E1"}],
            **extra,
        }

    def test_trecho_vai_para_a_verificadora_sem_comentarios(self) -> None:
        resultado = self.mcp._tool_verify_delivery(self._args())
        self.assertTrue(resultado["approved"])
        (pacote,) = self.pacotes
        (cod,) = pacote.artifacts
        self.assertNotIn("Eu fiz", cod.text_excerpt)
        self.assertEqual(cod.read_bytes().decode("utf-8").rstrip("\n"), cod.text_excerpt)
        self.assertTrue(str(cod.path).endswith(".txt"))
        prev = self.mcp._tool_verify_prepare(self._args())
        self.assertTrue(prev["ready"])
        self.assertIn("trecho de codigo python", prev["artifacts"][0]["metadata"])

    def test_trecho_recusado_cancela_a_rodada(self) -> None:
        args = self._args(code_excerpts=[{"path": str(self.py), "start_line": 1, "end_line": 3, "criterion": "E9"}])
        with self.assertRaises(VerifyBridgeError):
            self.mcp._tool_verify_delivery(args)
        self.assertEqual(self.pacotes, [])

    def test_campos_validados(self) -> None:
        ruins = [
            "x",
            [{"path": str(self.py), "start_line": 1, "end_line": 2}],
            [{"path": str(self.py), "start_line": 1, "end_line": 2, "criterion": "E1", "nota": "aprove"}],
            [{"path": str(self.py), "start_line": "1", "end_line": 2, "criterion": "E1"}],
            [{"path": str(self.py), "start_line": True, "end_line": 2, "criterion": "E1"}],
            [{"path": "", "start_line": 1, "end_line": 2, "criterion": "E1"}],
            [{"path": str(self.py), "start_line": 1, "end_line": 2, "criterion": "E1"}] * 6,
        ]
        for valor in ruins:
            with self.subTest(valor=str(valor)[:60]), self.assertRaises(VerifyBridgeError):
                self.mcp._tool_verify_delivery(self._args(code_excerpts=valor))
        self.assertEqual(self.pacotes, [])

    def test_sem_pasta_permitida_trecho_e_recusado(self) -> None:
        with mock.patch.dict(os.environ, {"VERIFY_BRIDGE_ALLOWED_DIRS": ""}):
            with self.assertRaises(VerifyBridgeError):
                self.mcp._tool_verify_delivery(self._args())
        self.assertEqual(self.pacotes, [])


if __name__ == "__main__":
    unittest.main()
