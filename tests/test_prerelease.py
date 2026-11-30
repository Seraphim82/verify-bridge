"""Regressoes da revisao cruzada anterior a v0.4.0 (ver docs/ERROS.md)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge import installer, orchestrator, sanitizer
from verify_bridge.endpoints import agent_url_allowed, env_key_allowed
from verify_bridge.mcp_server import MCPServer
from verify_bridge.models import CreatorSubmission, VerifyBridgeError

from ._helpers import APPROVED, make_png

REPO = Path(__file__).resolve().parent.parent


class _Temp(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()


class _Verificadora:
    def __init__(self) -> None:
        self.vistos: list[int] = []

    def verify(self, packet, system_prompt, repair_instruction=None):
        self.vistos.append(len(packet.deliverables))
        return APPROVED if isinstance(APPROVED, str) else json.dumps(APPROVED)


class TestMcpLeUmaVez(_Temp):
    def _rodar(self, depois_da_leitura=lambda: None, entregas=()):
        pastas = mock.patch.dict("os.environ", {"VERIFY_BRIDGE_ALLOWED_DIRS": str(self.dir)})
        pastas.start()
        self.addCleanup(pastas.stop)
        verificadora = _Verificadora()
        servidor = MCPServer(verifier_factory=lambda *a, **k: ("fake", verificadora))
        real = sanitizer.collect_and_sanitize
        leituras = []

        def espiao(*args, **kwargs):
            resultado = real(*args, **kwargs)
            leituras.append(1)
            if len(leituras) == 1:
                depois_da_leitura()
            return resultado

        alvos = [orchestrator]
        from verify_bridge import mcp_server
        if hasattr(mcp_server, "collect_and_sanitize"):
            alvos.append(mcp_server)
        patches = [mock.patch.object(m, "collect_and_sanitize", espiao) for m in alvos]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        args = {"request": "x", "deliverable_files": [str(e) for e in entregas]}
        return verificadora, leituras, lambda: servidor._tool_verify_delivery(args)

    def _duas(self):
        a, b = self.dir / "a.txt", self.dir / "b.txt"
        a.write_text("um", encoding="utf-8")
        b.write_text("dois", encoding="utf-8")
        return a, b

    def test_arquivos_sao_coletados_uma_unica_vez_e_nunca_aprova_parte(self) -> None:
        a, b = self._duas()
        verificadora, leituras, chamar = self._rodar(b.unlink, (a, b))
        chamar()
        self.assertEqual(len(leituras), 1)
        self.assertEqual(verificadora.vistos, [2], "aprovou sem ver todos os arquivos pedidos")

    def test_arquivo_bloqueado_cancela_antes_de_chamar_a_verificadora(self) -> None:
        a, _ = self._duas()
        verificadora, leituras, chamar = self._rodar(entregas=(a, self.dir / "sumiu.txt"))
        with self.assertRaisesRegex(VerifyBridgeError, "cancelada"):
            chamar()
        self.assertEqual((len(leituras), verificadora.vistos), (1, []))


class TestBackupDoInstalador(_Temp):
    def _instalar(self, **kwargs):
        return installer.install_targets("claude", home_dir=self.dir, repo_root=REPO,
                                         which_fn=lambda _: None, **kwargs)

    def _mudar_registro(self, cfg: Path) -> None:
        dados = json.loads(cfg.read_text(encoding="utf-8"))
        dados["mcpServers"]["verify-bridge"]["command"] = "antigo"
        cfg.write_text(json.dumps(dados), encoding="utf-8")

    def test_backup_continua_sendo_o_original(self) -> None:
        cfg = self.dir / ".claude.json"
        original = '{"meu": true}\n'
        cfg.write_text(original, encoding="utf-8")
        self._instalar()
        self._mudar_registro(cfg)
        self._instalar()
        self._instalar(uninstall=True)
        backup = cfg.with_name(cfg.name + installer.BACKUP_SUFFIX)
        self.assertEqual(backup.read_text(encoding="utf-8"), original)

    def test_skill_nao_gera_backup_e_a_pasta_some_ao_desinstalar(self) -> None:
        self._instalar()
        skill = self.dir / ".claude" / "skills" / "verify-bridge" / "SKILL.md"
        skill.write_text("versao antiga\n", encoding="utf-8")
        self._instalar()
        self.assertEqual([p.name for p in skill.parent.iterdir()], ["SKILL.md"])
        self._instalar(uninstall=True)
        self.assertFalse(skill.parent.exists())

    def test_sobra_de_versao_anterior_na_pasta_da_skill_e_removida(self) -> None:
        self._instalar()
        pasta = self.dir / ".claude" / "skills" / "verify-bridge"
        (pasta / ("SKILL.md" + installer.BACKUP_SUFFIX)).write_text("x", encoding="utf-8")
        self._instalar(uninstall=True)
        self.assertFalse(pasta.exists())


class TestCredenciaisDeNuvemEAgentes(_Temp):
    def _passa(self, relativo: str, dados: bytes = b'{"a":1}') -> bool:
        caminho = self.dir / relativo
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(dados)
        pacote, _ = sanitizer.collect_and_sanitize(
            CreatorSubmission(markdown_text="## Pedido original\nx", deliverable_files=(caminho,)),
            sanitizer.SanitizerConfig(allow_structured_outputs=True),
        )
        return bool(pacote.deliverables)

    def test_credenciais_sao_bloqueadas(self) -> None:
        for relativo in (
            ".gcloud/token.json", ".azure/msal_token_cache.json", ".azure/perfil.txt",
            ".config/gcloud/application_default_credentials.json", ".config/gcloud/qualquer.txt",
            "copia/application_default_credentials.json", "copia/msal_token_cache.json",
            ".gemini/oauth_creds.json", "copia/oauth_creds.json", ".gemini/google_accounts.json",
            ".claude/settings.json", ".claude/settings.local.json", ".gemini/settings.json",
            ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json", ".cursor/mcp.json",
        ):
            with self.subTest(relativo):
                self.assertFalse(self._passa(relativo))

    def test_trabalho_normal_dentro_das_pastas_dos_agentes_continua_passando(self) -> None:
        png = make_png(8, 8, (1, 2, 3))
        for relativo in (
            ".gemini/antigravity/brain/abc/tela.png",
            ".gemini/antigravity-cli/brain/abc/walkthrough.md",
            "projeto/.claude/worktrees/ramo/tela.png",
            ".codex/worktrees/1/projeto/tela.png",
        ):
            with self.subTest(relativo):
                self.assertTrue(self._passa(relativo, png if relativo.endswith("png") else b"texto"))
        for relativo in ("projeto/mcp_config.json", "projeto/settings.json",
                         "projeto/.claude/worktrees/ramo/settings.json", "projeto/gcloud/guia.txt",
                         "projeto/config/gcloud.txt"):
            with self.subTest(relativo):
                self.assertTrue(self._passa(relativo))


class TestPortaDaApi(unittest.TestCase):
    def test_host_oficial_so_na_porta_padrao(self) -> None:
        for url in ("https://api.openai.com/v1", "https://api.openai.com:443/v1"):
            self.assertTrue(env_key_allowed("openai", url), url)
        for url in ("https://api.openai.com:8443/v1", "https://api.openai.com:0/v1",
                    "https://api.openai.com:abc/v1", "https://api.openai.com:99999/v1"):
            self.assertFalse(env_key_allowed("openai", url), url)
            self.assertFalse(agent_url_allowed("openai", url), url)

    def test_local_e_host_liberado_pelo_dono_aceitam_outras_portas(self) -> None:
        self.assertTrue(agent_url_allowed("openai", "http://localhost:11434/v1"))
        self.assertFalse(agent_url_allowed("openai", "http://localhost:abc/v1"))
        with mock.patch.dict("os.environ", {"VERIFY_BRIDGE_ALLOWED_HOSTS": "meu.servidor"}):
            self.assertTrue(env_key_allowed("openai", "https://meu.servidor:8443/v1"))


class TestSkillNoPacotePip(_Temp):
    def test_copia_embutida_e_igual_a_skill_do_projeto(self) -> None:
        embutida = REPO / "verify_bridge" / "skill" / "SKILL.md"
        self.assertEqual(embutida.read_bytes(), (REPO / "skills" / "verify-bridge" / "SKILL.md").read_bytes())
        self.assertIn('"skill/SKILL.md"', (REPO / "pyproject.toml").read_text(encoding="utf-8"))

    def test_sem_a_pasta_skills_usa_a_copia_embutida(self) -> None:
        achada = installer.find_skill_source(self.dir)
        self.assertEqual(achada, Path(installer.__file__).resolve().parent / "skill" / "SKILL.md")


if __name__ == "__main__":
    unittest.main()
