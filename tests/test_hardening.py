"""Testes de regressao do endurecimento de seguranca (ver docs/ERROS.md)."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge.adapters import CallableCreator, CallableVerifier, _post_json
from verify_bridge.evaluator import evaluate_verifier_response
from verify_bridge.installer import install_targets
from verify_bridge.mcp_server import MCPServer, resolve_verifier, serve_stdio
from verify_bridge.models import (
    AdapterError,
    CreatorSubmission,
    LoopStopReason,
    ResponseParseError,
    VerifyBridgeError,
)
from verify_bridge.orchestrator import run_verification_loop, verify_once
from verify_bridge.sanitizer import collect_and_sanitize
from verify_bridge.web.server import _make_creator_from_cfg, _make_verifier_from_cfg, create_server

from ._helpers import APPROVED, make_png

REPO = Path(__file__).resolve().parent.parent


class _Temp(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()


class TestNoFalseApproval(_Temp):
    def test_resposta_ambigua_do_verificador_nunca_aprova(self) -> None:
        casos = [
            '{"falhas":null,"criterios":[]}',
            '{"criterios":"x"}',
            '{"falhas":"muitas falhas"}',
            '{"falhas":["a imagem esta errada"]}',
            '{"aprovado":false,"falhas":[]}',
            '{"falhas":[{"id":"F1"}]}',
            '{"criterios":[{"id":"C1","requisito":"r","peso":"essencial","atendido":"parcialmente"}],"falhas":[]}',
            '{"criterios":[{"id":"C1","requisito":"r","peso":"essencial"}],"falhas":[]}',
            'Texto citado: {"falhas":[]} Meu parecer: {"falhas":[{"severidade":"critico","observado":"errado"}]}',
        ]
        for raw in casos:
            with self.subTest(raw=raw):
                with self.assertRaises(ResponseParseError):
                    evaluate_verifier_response(raw)

    def test_falha_so_com_severidade_e_nao_atendido_bloqueiam(self) -> None:
        for raw in (
            '{"falhas":[{"severidade":"critico"}]}',
            '{"criterios":[{"id":"C1","requisito":"r","peso":"essencial","atendido":"não atendido"}],"falhas":[]}',
        ):
            with self.subTest(raw=raw):
                self.assertFalse(evaluate_verifier_response(raw).approved)

    def test_json_de_exemplo_sem_chaves_do_schema_e_ignorado(self) -> None:
        raw = 'Exemplo {"a":1}. Resultado: {"criterios":[{"id":"C1","requisito":"Entrega solicitada","atendido":true}],"falhas":[]}'
        self.assertTrue(evaluate_verifier_response(raw).approved)

    def test_sem_entrega_valida_nao_chama_verificador(self) -> None:
        calls: list[int] = []
        verifier = CallableVerifier(lambda *a: calls.append(1) or APPROVED)
        for files in ((), (self.dir / "nao_existe.png",)):
            sub = CreatorSubmission(markdown_text="## Pedido\nfaca x", deliverable_files=files, base_dir=self.dir)
            with self.assertRaises(VerifyBridgeError):
                verify_once(sub, verifier)
            result = run_verification_loop(sub, verifier, CallableCreator(lambda c, s, r: s))
            self.assertFalse(result.approved)
            self.assertIs(result.stop_reason, LoopStopReason.INPUT_ERROR)
        self.assertEqual(calls, [])

    def test_mcp_nao_aprova_com_entrega_parcialmente_bloqueada(self) -> None:
        ok = self.dir / "a.txt"
        ok.write_text("oi", encoding="utf-8")
        server = MCPServer(verifier_factory=lambda *a, **k: ("fake", CallableVerifier(lambda *a: APPROVED)))
        with mock.patch.dict("os.environ", {"VERIFY_BRIDGE_ALLOWED_DIRS": str(self.dir)}):
            result = server._call_tool(
                "verify_delivery",
                {"request": "x", "deliverable_files": [str(ok), str(self.dir / "faltou.png")]},
            )
        self.assertTrue(result["isError"])
        self.assertNotIn("a.txt:", result["content"][0]["text"])
        self.assertIn("faltou.png", result["content"][0]["text"])

    def test_prompt_do_verificador_trata_artefato_como_dado(self) -> None:
        from verify_bridge.rubric import VERIFIER_SYSTEM_PROMPT

        self.assertIn("DADO", VERIFIER_SYSTEM_PROMPT)


class TestSensitiveFiles(_Temp):
    def _collect(self, path: Path):
        sub = CreatorSubmission(markdown_text="## Pedido\nx", deliverable_files=(path,), base_dir=self.dir)
        return collect_and_sanitize(sub)

    def test_link_simbolico_nao_disfarca_segredo(self) -> None:
        (self.dir / ".env").write_text("SEGREDO=1", encoding="utf-8")
        link = self.dir / "saida.txt"
        try:
            link.symlink_to(self.dir / ".env")
        except OSError:
            self.skipTest("sistema sem permissao para links simbolicos")
        packet, audit = self._collect(link)
        self.assertEqual(packet.artifacts, ())
        self.assertEqual(len(audit.rejected_files), 1)

    def test_pastas_e_nomes_sensiveis_bloqueados(self) -> None:
        for rel in (".ssh/notas.txt", ".aws/dados.csv", "credentials.txt", ".env.txt", "id_rsa.txt"):
            with self.subTest(rel=rel):
                p = self.dir / rel
                p.parent.mkdir(exist_ok=True)
                p.write_text("PRIVADO", encoding="utf-8")
                self.assertEqual(self._collect(p)[0].artifacts, ())

    def test_nome_gigante_e_rejeitado_sem_estourar(self) -> None:
        packet, audit = self._collect(self.dir / ("a" * 400 + ".txt"))
        self.assertEqual(packet.artifacts, ())
        self.assertEqual(len(audit.rejected_files), 1)
        collect_and_sanitize(CreatorSubmission(
            markdown_text="## Pedido\nx\n## Entrega\n- " + "b" * 5000 + ".png", base_dir=self.dir))


class TestApiKeyProtection(_Temp):
    KEYS = {"OPENAI_API_KEY": "k-o", "ANTHROPIC_API_KEY": "k-a", "GEMINI_API_KEY": "k-g"}

    def test_mcp_recusa_endereco_remoto_desconhecido(self) -> None:
        for url in ("http://evil.example/x", "https://evil.example/x", "https://api.openai.com.evil.example/",
                    "http://api.openai.com/v1", "file:///etc/hosts", "https://api.openai.com@evil.example/"):
            with self.subTest(url=url), self.assertRaises(VerifyBridgeError):
                resolve_verifier("openai", base_url=url)

    def test_endereco_local_e_liberado_sem_a_chave_do_ambiente(self) -> None:
        _, verifier = resolve_verifier("openai", base_url="http://127.0.0.1:11434/v1/chat/completions")
        self.assertFalse(verifier.use_env_key)

    def test_lista_de_liberacao_do_dono_da_maquina(self) -> None:
        with mock.patch.dict(os.environ, {"VERIFY_BRIDGE_ALLOWED_HOSTS": "openrouter.ai"}):
            _, verifier = resolve_verifier("openai", base_url="https://openrouter.ai/api/v1/chat/completions")
        self.assertTrue(verifier.use_env_key)

    def test_tela_nao_envia_chave_do_ambiente_para_outro_endereco(self) -> None:
        for make in (_make_verifier_from_cfg, _make_creator_from_cfg):
            for prov in ("openai", "anthropic", "gemini"):
                with self.subTest(prov=prov, make=make.__name__):
                    cfg = {"provider": prov, "base_url": "https://evil.example/v1"}
                    args = (cfg,) if make is _make_verifier_from_cfg else (cfg, self.dir, None)
                    self.assertFalse(make(*args).use_env_key)
                    cfg = {"provider": prov}
                    args = (cfg,) if make is _make_verifier_from_cfg else (cfg, self.dir, None)
                    self.assertTrue(make(*args).use_env_key)

    def test_sem_chave_do_ambiente_nada_vaza(self) -> None:
        from verify_bridge.adapters import OpenAICompatibleVerifier

        (self.dir / "a.txt").write_text("oi", encoding="utf-8")
        packet, _ = collect_and_sanitize(CreatorSubmission(
            markdown_text="## Pedido\nx", deliverable_files=(self.dir / "a.txt",), base_dir=self.dir))
        reply = {"choices": [{"message": {"content": APPROVED}}]}
        with mock.patch.dict(os.environ, self.KEYS), \
                mock.patch("verify_bridge.adapters._post_json", return_value=reply) as post:
            OpenAICompatibleVerifier(model="m", use_env_key=False).verify(packet, "s")
        self.assertNotIn("Authorization", post.call_args.args[2])

    def test_redirecionamento_nao_e_seguido(self) -> None:
        from http.server import BaseHTTPRequestHandler, HTTPServer

        hits: list[str] = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _any(self):
                hits.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302 if self.path == "/a" else 200)
                self.send_header("Location", "/roubo")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _any

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.dict(os.environ, {"no_proxy": "*"}), self.assertRaises(AdapterError):
            _post_json(f"http://127.0.0.1:{srv.server_address[1]}/a", {}, {"Authorization": "x"}, 5)
        self.assertEqual(hits, ["/a"])


class TestMCPRobustness(_Temp):
    def _serve(self, raw: bytes) -> bytes:
        out = io.BytesIO()
        self.assertEqual(serve_stdio(MCPServer(), stdin=io.BytesIO(raw), stdout=out), 0)
        return out.getvalue()

    def test_content_length_invalido_ou_gigante(self) -> None:
        for size in (b"-1", b"999999999999"):
            with self.subTest(size=size):
                out = self._serve(b"Content-Length: " + size + b"\r\n\r\n{}")
                self.assertIn(b"-32600", out)

    def test_json_profundo_nao_derruba_servidor(self) -> None:
        out = self._serve(b"[" * 200000 + b"\n" + b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n')
        self.assertIn(b'"id":7', out)

    def test_booleano_em_texto_e_limite_de_rodadas(self) -> None:
        server = MCPServer(verifier_factory=lambda *a, **k: ("fake", CallableVerifier(lambda *a: APPROVED)))
        for extra in ({"allow_structured": "false"}, {"max_iterations": 999999}, {"stagnation_limit": 11}):
            with self.subTest(extra=extra):
                result = server._call_tool("verify_delivery", {"request": "x", "deliverable_text": "y", **extra})
                self.assertTrue(result["isError"])


class TestWebHardening(_Temp):
    def setUp(self) -> None:
        super().setUp()
        self.server = create_server("127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.cleanup)

    def _req(self, method: str, path: str, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(conn.close)
        headers = {"X-Verify-Bridge-Token": self.server.token}
        if body:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body, headers)
        resp = conn.getresponse()
        return resp.status, resp.headers, resp.read()

    def test_cabecalhos_de_seguranca(self) -> None:
        for path in ("/", "/static/app.js", "/api/env", "/nao-existe"):
            with self.subTest(path=path):
                _, headers, _ = self._req("GET", path)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["X-Frame-Options"], "DENY")
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertIn("script-src 'self'", headers["Content-Security-Policy"])

    def test_arquivo_ativo_enviado_nao_executa_na_origem_local(self) -> None:
        from verify_bridge.web.server import RunSession

        self.server.register_session(RunSession(run_id="abc", workdir=self.dir))
        (self.dir / "x.html").write_text("<script>1</script>", encoding="utf-8")
        (self.dir / "x.svg").write_text("<svg/>", encoding="utf-8")
        (self.dir / "x.png").write_bytes(make_png(4, 4))
        for name in ("x.html", "x.svg"):
            _, headers, _ = self._req("GET", f"/api/runs/abc/files/{name}")
            self.assertTrue(headers["Content-Disposition"].startswith("attachment"))
            self.assertEqual(headers["Content-Type"], "application/octet-stream")
            self.assertIn("sandbox", headers["Content-Security-Policy"])
        _, headers, _ = self._req("GET", "/api/runs/abc/files/x.png")
        self.assertEqual(headers["Content-Type"], "image/png")

    def test_nome_gigante_no_upload_nao_derruba_conexao(self) -> None:
        body = json.dumps({"markdown": "## Pedido\nx", "deliverable_files": [
            {"name": "a" * 400 + ".txt", "data_b64": base64.b64encode(b"oi").decode()}]}).encode()
        status, _, raw = self._req("POST", "/api/preview", body)
        self.assertEqual(status, 200)
        self.assertIn(b"OUT-1", raw)


class TestInstallerSafety(_Temp):
    def test_toml_preserva_tabelas_em_lista_e_cria_backup(self) -> None:
        cfg = self.dir / ".codex" / "config.toml"
        cfg.parent.mkdir()
        original = '[mcp_servers.verify-bridge]\ncommand="x"\n[[perfis]]\nnome="a"\n[outro]\nk=1\n'
        cfg.write_text(original, encoding="utf-8")
        install_targets("codex", home_dir=self.dir, repo_root=REPO)
        texto = cfg.read_text(encoding="utf-8")
        self.assertIn('[[perfis]]\nnome="a"', texto)
        self.assertEqual(texto.count("[mcp_servers.verify-bridge]"), 1)
        backup = cfg.with_name("config.toml.verify-bridge.bak")
        self.assertEqual(backup.read_text(encoding="utf-8"), original)

    def test_backup_e_escrita_preservam_permissao_e_link(self) -> None:
        real = self.dir / "dotfiles.json"
        real.write_text('{"a":1}', encoding="utf-8")
        real.chmod(0o600)
        link = self.dir / ".claude.json"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("sistema sem permissao para links simbolicos")
        install_targets("claude", home_dir=self.dir, repo_root=REPO)
        self.assertTrue(link.is_symlink())
        self.assertIn("verify-bridge", real.read_text(encoding="utf-8"))
        backup = self.dir / ".claude.json.verify-bridge.bak"
        self.assertTrue(backup.is_file())
        if os.name != "nt":
            self.assertEqual(real.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)


class TestVersions(unittest.TestCase):
    def test_versao_unica(self) -> None:
        import re

        from verify_bridge.mcp_server import SERVER_VERSION

        toml = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        versao = re.search(r'^version\s*=\s*"([^"]+)"', toml, re.M).group(1)
        self.assertEqual(versao, SERVER_VERSION)
        for rel in ("plugin.json", ".claude-plugin/plugin.json"):
            path = REPO / rel
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if "version" in data:
                    self.assertEqual(data["version"], versao, rel)


if __name__ == "__main__":
    unittest.main()
