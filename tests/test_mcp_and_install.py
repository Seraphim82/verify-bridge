"""Testes do servidor MCP (stdio) e do instalador automatico de MCP + Skill."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from verify_bridge.adapters import CallableVerifier
from verify_bridge.installer import (
    SERVER_KEY,
    detect_targets,
    install_targets,
)
from verify_bridge.mcp_server import (
    MCPServer,
    resolve_verifier,
    serve_stdio,
)
from verify_bridge.models import ArtifactKind, VerifyBridgeError


def _make_approved_response() -> str:
    return json.dumps(
        {
            "criterios": [
                {"id": "C1", "requisito": "Texto claro e fiel", "peso": "essencial", "atendido": True}
            ],
            "falhas": [],
        }
    )


def _make_rejected_response(observed: str = "Falta o titulo solicitado") -> str:
    return json.dumps(
        {
            "criterios": [
                {"id": "C1", "requisito": "Incluir titulo solicitado", "peso": "essencial", "atendido": False}
            ],
            "falhas": [
                {
                    "id": "F1",
                    "criterio_id": "C1",
                    "severidade": "critico",
                    "observado": observed,
                    "esperado": "Titulo 'Verification Society' presente",
                    "acao": "Adicionar o titulo 'Verification Society' no topo",
                    "evidencia": "OUT-1",
                }
            ],
        }
    )


class TestMCPServer(unittest.TestCase):
    def test_handshake_and_tools_list_ndjson(self) -> None:
        server = MCPServer()
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        ]
        stdin = io.BytesIO(("\n".join(json.dumps(r) for r in reqs) + "\n").encode("utf-8"))
        stdout = io.BytesIO()

        rc = serve_stdio(server, stdin=stdin, stdout=stdout)
        self.assertEqual(rc, 0)

        lines = [json.loads(line) for line in stdout.getvalue().decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)  # notificacao nao gera resposta
        self.assertEqual(lines[0]["id"], 1)
        self.assertEqual(lines[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "verify-bridge")
        self.assertEqual(lines[1]["id"], 2)
        self.assertEqual(lines[1]["result"], {})
        tool_names = {t["name"] for t in lines[2]["result"]["tools"]}
        self.assertEqual(tool_names, {"verify_status", "verify_prepare", "verify_delivery", "verify_reset_session", "verify_request_access"})

    def test_content_length_framing(self) -> None:
        server = MCPServer()
        body = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")
        framed = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        stdin = io.BytesIO(framed)
        stdout = io.BytesIO()

        rc = serve_stdio(server, stdin=stdin, stdout=stdout)
        self.assertEqual(rc, 0)

        raw = stdout.getvalue()
        self.assertTrue(raw.startswith(b"Content-Length:"))
        _, payload_bytes = raw.split(b"\r\n\r\n", 1)
        resp = json.loads(payload_bytes.decode("utf-8"))
        self.assertEqual(resp["id"], 9)
        self.assertEqual(resp["result"], {})

    def test_verify_status_tool(self) -> None:
        fake_subs = [
            {"id": "claude", "label": "Claude", "installed": True, "logged_in": True, "detail": "Logado"},
            {"id": "antigravity", "label": "Antigravity", "installed": True, "logged_in": False, "detail": "Sem login"},
            {"id": "codex", "label": "Codex", "installed": False, "logged_in": False, "detail": "Nao instalado"},
        ]
        server = MCPServer(status_checker=lambda use_cache=True: fake_subs)
        resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "verify_status", "arguments": {}}}
        )
        assert resp is not None
        result = resp["result"]
        self.assertFalse(result["isError"])
        self.assertIn("sub_claude", result["structuredContent"]["ready_verifiers"])

    def test_verify_prepare_matches_delivery_without_calling_verifier_or_using_a_round(self) -> None:
        response = json.dumps({
            "criterios": [{"id": "E1", "requisito": "Citar a padaria", "atendido": True}],
            "falhas": [],
        })
        factory = Mock(return_value=("gemini", CallableVerifier(lambda *_: response)))
        server = MCPServer(verifier_factory=factory)
        arguments = {
            "request": "Escreva um slogan.",
            "criteria": ["Citar a padaria"],
            "deliverable_text": "Trigo Bom, sempre fresquinho.",
        }

        preview = server.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "verify_prepare", "arguments": arguments},
        })["result"]["structuredContent"]
        factory.assert_not_called()
        self.assertTrue(preview["ready"])
        self.assertEqual(preview["criteria"], [{"id": "E1", "requirement": "Citar a padaria"}])
        self.assertEqual(preview["artifacts"][0]["label"], "OUT-1")

        delivery = server.handle_message({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "verify_delivery", "arguments": arguments},
        })["result"]["structuredContent"]
        self.assertTrue(delivery["approved"])
        self.assertEqual(delivery["iteration"], 1)
        self.assertEqual(preview["request"], delivery["sent_request"])
        self.assertEqual([a["metadata"] for a in preview["artifacts"]], delivery["sent_artifacts"])

    def test_verify_prepare_reports_blocked_files_and_unsupported_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "evidencia.pdf").write_bytes(b"%PDF-1.4\n")
            (root / "codigo.py").write_text("pass", encoding="utf-8")
            with patch("verify_bridge.mcp_server.owner_allowed_dirs", return_value=(root,)):
                result = MCPServer().handle_message({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "verify_prepare", "arguments": {
                        "request": "Confira o PDF.",
                        "base_dir": str(root),
                        "deliverable_files": ["evidencia.pdf", "codigo.py"],
                        "verifier": "openai",
                    }},
                })["result"]
        self.assertFalse(result["isError"])
        preview = result["structuredContent"]
        self.assertFalse(preview["ready"])
        self.assertEqual(preview["artifacts"][0]["kind"], ArtifactKind.DOCUMENT.value)
        self.assertIn("codigo.py", preview["rejected_files"][0]["path"])
        self.assertIn("nao envia PDF", " ".join(preview["problems"]))

    def test_verify_delivery_sanitizes_tracks_stagnation_and_resets(self) -> None:
        captured_packets: list[str] = []
        responses = [
            _make_rejected_response("Falta o titulo"),
            _make_rejected_response("Falta o titulo"),  # mesma falha -> estagnado!
            _make_approved_response(),
        ]

        def fake_verify(packet, system_prompt, repair_instruction):
            captured_packets.append(packet.original_prompt)
            return responses.pop(0)

        server = MCPServer(
            verifier_factory=lambda name, **kw: ("sub_antigravity", CallableVerifier(fake_verify))
        )

        # Rodada 1 (reprovada, mas ainda pode iterar; inclui bloco de codigo que deve ser removido)
        r1 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "verify_delivery",
                    "arguments": {
                        "request": "Criar texto com titulo Verification Society.\n```python\nprint('segredo')\n```",
                        "deliverable_text": "Texto inicial sem titulo.",
                        "session_id": "capa-v1",
                        "exclude_verifier": "claude",
                    },
                },
            }
        )
        assert r1 is not None
        sc1 = r1["result"]["structuredContent"]
        self.assertFalse(r1["result"]["isError"])
        self.assertFalse(sc1["approved"])
        self.assertEqual(sc1["iteration"], 1)
        self.assertFalse(sc1["stagnated"])
        self.assertFalse(sc1["should_stop"])
        self.assertEqual(sc1["counts"]["critico"], 1)
        self.assertNotIn("print('segredo')", captured_packets[0])
        self.assertNotIn("print('segredo')", sc1["sent_request"])

        # Rodada 2 (mesma falha bloqueante -> estagnado!)
        r2 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "verify_delivery",
                    "arguments": {
                        "request": "Criar texto com titulo Verification Society.",
                        "deliverable_text": "Texto ainda sem titulo.",
                        "session_id": "capa-v1",
                    },
                },
            }
        )
        assert r2 is not None
        sc2 = r2["result"]["structuredContent"]
        self.assertFalse(sc2["approved"])
        self.assertEqual(sc2["iteration"], 2)
        self.assertTrue(sc2["stagnated"])
        self.assertTrue(sc2["should_stop"])
        self.assertEqual(sc2["stop_reason"], "estagnado")

        # Reset e rodada 1 nova -> APROVADO
        rr = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "verify_reset_session", "arguments": {"session_id": "capa-v1"}},
            }
        )
        assert rr is not None
        self.assertEqual(rr["result"]["structuredContent"]["cleared_sessions"], ["capa-v1"])

        r3 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "verify_delivery",
                    "arguments": {
                        "request": "Criar texto com titulo Verification Society.",
                        "deliverable_text": "Verification Society\nTexto completo.",
                        "session_id": "capa-v1",
                    },
                },
            }
        )
        assert r3 is not None
        sc3 = r3["result"]["structuredContent"]
        self.assertTrue(sc3["approved"])
        self.assertEqual(sc3["iteration"], 1)
        self.assertTrue(sc3["should_stop"])
        self.assertEqual(sc3["stop_reason"], "aprovado")

    def test_auto_verifier_avoids_creator_family_and_blocks_cli(self) -> None:
        fake_subs = [
            {"id": "claude", "label": "Claude", "installed": True, "logged_in": True, "detail": "ok"},
            {"id": "antigravity", "label": "Antigravity", "installed": True, "logged_in": True, "detail": "ok"},
            {"id": "codex", "label": "Codex", "installed": False, "logged_in": False, "detail": "no"},
        ]
        chosen, _ = resolve_verifier(
            "auto",
            exclude_verifier="claude",
            status_checker=lambda use_cache=True: fake_subs,
        )
        self.assertEqual(chosen, "sub_antigravity")

        chosen2, _ = resolve_verifier(
            "auto",
            exclude_verifier="antigravity",
            status_checker=lambda use_cache=True: fake_subs,
        )
        self.assertEqual(chosen2, "sub_claude")

        with self.assertRaises(VerifyBridgeError):
            resolve_verifier("cli", status_checker=lambda use_cache=True: fake_subs)

    def test_mcp_rejects_missing_request(self) -> None:
        server = MCPServer()
        resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "verify_delivery", "arguments": {"request": "   "}},
            }
        )
        assert resp is not None
        self.assertTrue(resp["result"]["isError"])


class TestInstaller(unittest.TestCase):
    def test_detect_install_idempotent_dry_run_and_uninstall(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)

            # Simula configs pre-existentes do usuario (nao podem ser perdidas!)
            agy_cfg = home / ".gemini" / "config" / "mcp_config.json"
            agy_cfg.parent.mkdir(parents=True)
            agy_cfg.write_text(
                json.dumps({"mcpServers": {"outro-mcp": {"command": "foo"}}}, indent=2),
                encoding="utf-8",
            )

            claude_cfg = home / ".claude.json"
            claude_cfg.write_text(
                json.dumps({"theme": "dark", "mcpServers": {"ai-memory": {"command": "mem"}}}, indent=2),
                encoding="utf-8",
            )

            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text('model = "gpt-5"\n', encoding="utf-8")

            cursor_dir = home / ".cursor"
            cursor_dir.mkdir(parents=True)

            detected = detect_targets(home_dir=home, which_fn=lambda _: None)
            self.assertEqual(detected, ["antigravity", "claude", "codex", "cursor"])

            # Dry-run nao grava nada
            dry_res = install_targets("auto", home_dir=home, repo_root=repo_root, dry_run=True, which_fn=lambda _: None)
            self.assertEqual(len(dry_res), 4)
            self.assertTrue(all(r.mcp_changed and r.skill_changed for r in dry_res))
            self.assertNotIn(SERVER_KEY, json.loads(agy_cfg.read_text(encoding="utf-8"))["mcpServers"])

            # Instalacao real
            res1 = install_targets(
                "auto",
                home_dir=home,
                repo_root=repo_root,
                python_executable="/usr/bin/python3",
                which_fn=lambda _: None,
            )
            self.assertTrue(all(r.mcp_changed and r.skill_changed for r in res1))

            # Verifica preservacao das configs pre-existentes
            agy_data = json.loads(agy_cfg.read_text(encoding="utf-8"))
            self.assertIn("outro-mcp", agy_data["mcpServers"])
            self.assertEqual(agy_data["mcpServers"][SERVER_KEY]["args"], ["-m", "verify_bridge", "mcp"])
            self.assertEqual(agy_data["mcpServers"][SERVER_KEY]["env"]["PYTHONPATH"], str(repo_root.resolve()))

            claude_data = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertEqual(claude_data["theme"], "dark")
            self.assertIn("ai-memory", claude_data["mcpServers"])
            self.assertIn(SERVER_KEY, claude_data["mcpServers"])

            codex_text = codex_cfg.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-5"', codex_text)
            self.assertIn("[mcp_servers.verify-bridge]", codex_text)

            self.assertTrue((home / ".gemini" / "config" / "skills" / "verify-bridge" / "SKILL.md").is_file())
            self.assertTrue((home / ".claude" / "skills" / "verify-bridge" / "SKILL.md").is_file())
            self.assertTrue((home / ".codex" / "skills" / "verify-bridge" / "SKILL.md").is_file())
            self.assertTrue((home / ".cursor" / "skills" / "verify-bridge" / "SKILL.md").is_file())

            # Segunda execucao e 100% idempotente
            res2 = install_targets(
                "auto",
                home_dir=home,
                repo_root=repo_root,
                python_executable="/usr/bin/python3",
                which_fn=lambda _: None,
            )
            self.assertTrue(all((not r.mcp_changed) and (not r.skill_changed) for r in res2))

            # Uninstall remove somente o verify-bridge
            un = install_targets("all", home_dir=home, repo_root=repo_root, uninstall=True, which_fn=lambda _: None)
            self.assertTrue(all(r.mcp_changed and r.skill_changed for r in un))

            agy_after = json.loads(agy_cfg.read_text(encoding="utf-8"))
            self.assertIn("outro-mcp", agy_after["mcpServers"])
            self.assertNotIn(SERVER_KEY, agy_after["mcpServers"])

            claude_after = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertEqual(claude_after["theme"], "dark")
            self.assertIn("ai-memory", claude_after["mcpServers"])
            self.assertNotIn(SERVER_KEY, claude_after["mcpServers"])

            codex_after = codex_cfg.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-5"', codex_after)
            self.assertNotIn("verify-bridge", codex_after)
            self.assertFalse((home / ".claude" / "skills" / "verify-bridge" / "SKILL.md").exists())

    def test_installer_refuses_corrupt_json(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            claude_cfg = home / ".claude.json"
            claude_cfg.write_text("{corrompido", encoding="utf-8")
            with self.assertRaises(VerifyBridgeError):
                install_targets("claude", home_dir=home, repo_root=repo_root)
            # Nao sobrescreve arquivo corrompido
            self.assertEqual(claude_cfg.read_text(encoding="utf-8"), "{corrompido")


if __name__ == "__main__":
    unittest.main()
