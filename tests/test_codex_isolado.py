"""Codex preso a pasta temporaria: opcoes montadas e erro de versao antiga."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge import subscriptions as subs
from verify_bridge.models import AdapterError


class TestCodexIsolado(unittest.TestCase):
    def _argv(self, construtor, *args, programa=None, pedido="p"):
        with mock.patch.object(subs.shutil, "which", return_value=programa):
            argv, entrada = construtor(*args)
        # O pedido vai pela entrada padrao: depois de `-i`, seria lido como arquivo.
        self.assertEqual(entrada, pedido)
        self.assertNotIn("p", argv)
        return argv

    def test_le_so_a_pasta_e_o_minimo_do_sistema(self) -> None:
        casos = ((subs._codex_verifier, ("p", [], ""), "read"), (subs._codex_creator, ("p", ""), "write"))
        for construtor, args, acesso in casos:
            with self.subTest(acesso=acesso):
                argv = self._argv(construtor, *args)
                regras = next(a for a in argv if a.startswith("permissions.verify-bridge.filesystem="))
                self.assertIn('":minimal"="read"', regras)
                self.assertIn(f'":workspace_roots"={{"."="{acesso}"}}', regras)
                if os.name != "nt":
                    self.assertIn('"/private/tmp"="none"', regras)
                self.assertIn('default_permissions="verify-bridge"', argv)
                self.assertIn('approval_policy="never"', argv)
                self.assertIn("--ignore-user-config", argv)
                # Estes modos deixam ler o computador inteiro.
                for proibido in ("--sandbox", "-s", "read-only", "workspace-write", "danger-full-access"):
                    self.assertNotIn(proibido, argv)

    def test_sem_conectores_navegador_nem_busca(self) -> None:
        argv = self._argv(subs._codex_verifier, "p", [], "")
        desligados = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
        self.assertLessEqual({"apps", "plugins", "hooks", "browser_use", "computer_use"}, desligados)
        self.assertIn('web_search="disabled"', argv)

    def test_programa_pelo_caminho_real_e_so_ele_liberado(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            real = base / "versao" / "codex"
            real.parent.mkdir()
            real.write_text("")
            atalho = base / "codex"
            try:
                atalho.symlink_to(real)
            except OSError:
                self.skipTest("sem permissao para criar atalho")
            argv = self._argv(subs._codex_verifier, "p", [], "", programa=str(atalho))
            self.assertEqual(Path(argv[0]), real)
            regras = next(a for a in argv if a.startswith("permissions."))
            self.assertIn(subs.json.dumps(str(real)) + '="read"', regras)
            self.assertNotIn(subs.json.dumps(str(real.parent)) + "=", regras)

    def test_imagem_e_modelo_continuam(self) -> None:
        argv = self._argv(subs._codex_verifier, "p", ["OUT-1.png", "OUT-2.txt"], "modelo-x",
                          pedido="p" + subs.CODEX_IMAGE_RULE)  # nao aprovar o que nao ve
        self.assertEqual(argv[argv.index("-i") + 1], "OUT-1.png")
        self.assertNotIn("OUT-2.txt", argv)
        self.assertEqual(argv[argv.index("-m") + 1], "modelo-x")

    def test_versao_antiga_da_erro_e_nao_repete_sem_protecao(self) -> None:
        for aviso in ("error: unexpected argument '--ignore-user-config' found",
                      "Error: unknown configuration field `default_permissions` for -c/--config."):
            with self.subTest(aviso=aviso):
                falha = subprocess.CompletedProcess(["codex"], 2, "", aviso)
                with mock.patch.object(subs, "_run_cancellable", return_value=falha) as rodar:
                    with self.assertRaisesRegex(AdapterError, "Atualize o Codex"):
                        subs._run_tool(subs.TOOLS["codex"], ["codex"], None, ".", 5, None, "verificador")
                self.assertEqual(rodar.call_count, 1)


if __name__ == "__main__":
    unittest.main()
