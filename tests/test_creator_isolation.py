"""O criador por assinatura so enxerga copias; so as entregas voltam.

Regressao do teste feito no Mac em 30/11/2026: o criador Claude leu e gravou
fora da pasta. Aqui o programa e simulado; as opcoes reais sao conferidas por
scripts/teste_isolamento.py.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge import subscriptions
from verify_bridge.models import AdapterError, CorrectionPrompt, CreatorSubmission
from verify_bridge.subscriptions import SubscriptionCreator

PEDIDO = CorrectionPrompt(iteration=1, prompt_text="CORRIGIR", blocking_count=1, acceptable_count=0)


class TestCreatorIsolation(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name).resolve()
        self.projeto = raiz / "projeto"
        self.fora = raiz / "outra-pasta"
        self.projeto.mkdir()
        self.fora.mkdir()
        self.entrega = self.projeto / "resumo.txt"
        self.entrega.write_text("original", encoding="utf-8")
        self.vizinho = self.projeto / "vizinho.txt"
        self.vizinho.write_text("nao mexer", encoding="utf-8")
        (self.projeto / ".env").write_text("SEGREDO=1", encoding="utf-8")
        self.referencia = self.fora / "resumo.txt"  # mesmo nome da entrega, de proposito
        self.referencia.write_text("referencia", encoding="utf-8")
        self.visto: dict = {}

    def rodar(self, acao, *, codigo=0, referencias=None, entregas=None, ferramenta="claude"):
        def falso(argv, *, cwd, stdin_data=None, **_):
            sala = Path(cwd)
            self.visto = {
                "argv": argv, "sala": sala.resolve(), "prompt": stdin_data or argv[-1],
                "arquivos": sorted(p.relative_to(sala).as_posix() for p in sala.rglob("*") if p.is_file()),
            }
            acao(sala)
            return subprocess.CompletedProcess(argv, codigo, "PRONTO", "falhou" if codigo else "")

        envio = CreatorSubmission(
            markdown_text="x",
            deliverable_files=(self.entrega,) if entregas is None else entregas,
            reference_files=(self.referencia,) if referencias is None else referencias,
            base_dir=self.projeto,
        )
        criador = SubscriptionCreator(ferramenta, workdir=self.projeto)
        with mock.patch.object(subscriptions.shutil, "which", return_value="/bin/falso"), \
                mock.patch.object(subscriptions, "_run_cancellable", side_effect=falso):
            return criador.revise(PEDIDO, envio, None)  # type: ignore[arg-type]

    def test_claude_creator_flags_confine_files_and_block_mcp(self) -> None:
        self.rodar(lambda sala: None)
        argv = self.visto["argv"]
        self.assertIn("--restricted", argv)
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Edit,Write")
        self.assertEqual(argv[argv.index("--disallowedTools") + 1], "mcp__*")
        self.assertNotIn("--allowedTools", argv)
        self.assertNotIn("--add-dir", argv)

    def test_creator_sees_only_copies_never_the_user_folder(self) -> None:
        for ferramenta in ("claude", "antigravity", "codex"):
            with self.subTest(ferramenta):
                self.rodar(lambda sala: None, ferramenta=ferramenta)
                self.assertEqual(self.visto["arquivos"], ["_referencias/1_resumo.txt", "resumo.txt"])
                self.assertNotIn(self.projeto, (self.visto["sala"], *self.visto["sala"].parents))
                self.assertNotIn(str(self.projeto), self.visto["prompt"])
                self.assertNotIn(str(self.fora), self.visto["prompt"])
                self.assertFalse(self.visto["sala"].exists(), "pasta temporaria nao foi apagada")

    def test_only_deliverables_come_back(self) -> None:
        def acao(sala: Path) -> None:
            (sala / "resumo.txt").write_text("corrigido", encoding="utf-8")
            (sala / "_referencias" / "1_resumo.txt").write_text("alterada", encoding="utf-8")
            (sala / "vizinho.txt").write_text("sobrescrito", encoding="utf-8")
            (sala / "extra.txt").write_text("novo", encoding="utf-8")

        self.rodar(acao)
        self.assertEqual(self.entrega.read_text(encoding="utf-8"), "corrigido")
        self.assertEqual(self.referencia.read_text(encoding="utf-8"), "referencia")
        self.assertEqual(self.vizinho.read_text(encoding="utf-8"), "nao mexer")
        self.assertFalse((self.projeto / "extra.txt").exists())

    def test_failed_run_leaves_originals_untouched(self) -> None:
        acao = lambda sala: (sala / "resumo.txt").write_text("pela metade", encoding="utf-8")
        with self.assertRaises(AdapterError):
            self.rodar(acao, codigo=1)
        self.assertEqual(self.entrega.read_text(encoding="utf-8"), "original")

    def test_removed_deliverable_is_an_error_and_nothing_is_written(self) -> None:
        segunda = self.projeto / "outra.txt"
        segunda.write_text("original 2", encoding="utf-8")

        def acao(sala: Path) -> None:
            (sala / "resumo.txt").write_text("corrigido", encoding="utf-8")
            (sala / "outra.txt").unlink()

        with self.assertRaisesRegex(AdapterError, "outra.txt"):
            self.rodar(acao, entregas=(self.entrega, segunda))
        self.assertEqual(self.entrega.read_text(encoding="utf-8"), "original")
        self.assertEqual(segunda.read_text(encoding="utf-8"), "original 2")

    def test_sensitive_files_are_never_copied(self) -> None:
        self.rodar(lambda sala: None, referencias=(self.projeto / ".env", self.referencia))
        self.assertEqual(len(self.visto["arquivos"]), 2)
        self.assertFalse(any(".env" in a for a in self.visto["arquivos"]))
        with self.assertRaisesRegex(AdapterError, "sensivel"):
            self.rodar(lambda sala: None, entregas=(self.projeto / ".env",))

    def test_no_deliverable_or_missing_file_never_calls_the_program(self) -> None:
        for entregas in ((), (self.projeto / "nao-existe.txt",)):
            with self.subTest(entregas=entregas):
                self.visto = {}
                with self.assertRaises(AdapterError):
                    self.rodar(lambda sala: None, entregas=entregas)
                self.assertEqual(self.visto, {})


if __name__ == "__main__":
    unittest.main()
