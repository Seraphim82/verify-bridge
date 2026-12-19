"""Pedido de acesso: a IA pede pelo MCP, so o dono aprova (tela com senha)."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge import access_requests as acesso
from verify_bridge.mcp_server import MCPServer
from verify_bridge.models import VerifyBridgeError
from verify_bridge.web import server as web

from ._helpers import APPROVED

VAR = "VERIFY_BRIDGE_ALLOWED_DIRS"


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        dados = tempfile.TemporaryDirectory()
        self.addCleanup(dados.cleanup)
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        env = mock.patch.dict(os.environ, {acesso.HOME_ENV: dados.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(VAR, None)
        self.dir = Path(pasta.name).resolve()
        self.projeto = self.dir / "projeto"
        self.projeto.mkdir()
        (self.projeto / "entrega.txt").write_text("entrega", encoding="utf-8")
        self.verificadora_chamadas = 0

        def fabrica(*_a, **_k):
            base = self

            class V:
                def verify(self, packet, system_prompt, repair_instruction=None):
                    base.verificadora_chamadas += 1
                    return APPROVED if isinstance(APPROVED, str) else json.dumps(APPROVED)

            return "fake", V()

        self.mcp = MCPServer(verifier_factory=fabrica, status_checker=lambda **_k: [])

    def _entregar(self) -> dict:
        return self.mcp._tool_verify_delivery(
            {"request": "Fazer a entrega", "deliverable_files": [str(self.projeto / "entrega.txt")]}
        )

    def _pedir(self, *paths, reason="Conferir a entrega da pasta do projeto") -> dict:
        return self.mcp._tool_verify_request_access({"paths": [str(p) for p in paths], "reason": reason})


class TestPedidoPeloMcp(_Base):
    def test_pedir_nao_libera_nada_sozinho(self) -> None:
        with self.assertRaises(VerifyBridgeError):
            self._entregar()
        pedido = self._pedir(self.projeto)
        self.assertEqual(pedido["status"], "pendente")
        with self.assertRaises(VerifyBridgeError):
            self._entregar()
        self.assertEqual(self.verificadora_chamadas, 0)
        status = self.mcp._tool_verify_status({})
        self.assertEqual(status["pending_access_requests"][0]["id"], pedido["request_id"])
        self.assertEqual(status["granted_access"], [])

    def test_dono_aprova_e_a_verificacao_passa(self) -> None:
        pedido = self._pedir(self.projeto)
        acesso.decide(pedido["request_id"], approve=True)
        resultado = self._entregar()
        self.assertTrue(resultado["approved"])
        self.assertEqual(self.verificadora_chamadas, 1)
        self.assertEqual(self._pedir(self.projeto)["status"], "ja_permitido")

    def test_recusa_e_revogacao_voltam_a_bloquear(self) -> None:
        pedido = self._pedir(self.projeto)
        acesso.decide(pedido["request_id"], approve=False)
        with self.assertRaises(VerifyBridgeError):
            self._entregar()
        self.assertEqual(self.mcp._tool_verify_status({})["denied_access_requests"][0]["id"], pedido["request_id"])

        outro = self._pedir(self.projeto)
        acesso.decide(outro["request_id"], approve=True)
        self._entregar()
        self.assertTrue(acesso.revoke(outro["request_id"]))
        with self.assertRaises(VerifyBridgeError):
            self._entregar()

    def test_liberacao_expira(self) -> None:
        pedido = self._pedir(self.projeto)
        acesso.decide(pedido["request_id"], approve=True)
        depois = time.time() + acesso.GRANT_SECONDS + 1
        self.assertEqual(acesso.granted_paths(now=depois), ())
        with mock.patch.object(acesso.time, "time", return_value=depois):
            with self.assertRaises(VerifyBridgeError):
                self._entregar()

    def test_pedido_sem_resposta_expira(self) -> None:
        pedido = self._pedir(self.projeto)
        with self.assertRaises(VerifyBridgeError):
            acesso.decide(pedido["request_id"], approve=True, now=time.time() + acesso.PENDING_SECONDS + 1)

    def test_recusa_pastas_amplas_sensiveis_e_invalidas(self) -> None:
        ssh = self.dir / ".ssh"
        ssh.mkdir()
        casos = [self.dir.anchor, self.dir / "nao-existe", ssh, "relativa/pasta"]
        with mock.patch.object(Path, "home", return_value=self.dir):
            casos.append(self.dir)
            for caminho in casos:
                with self.subTest(caminho=str(caminho)), self.assertRaises(VerifyBridgeError):
                    self._pedir(caminho)
        self.assertEqual(acesso.snapshot()["pending"], [])

    def test_exige_motivo_e_limita_quantidade(self) -> None:
        for motivo in (None, "", "   "):
            with self.subTest(motivo=motivo), self.assertRaises(VerifyBridgeError):
                self.mcp._tool_verify_request_access({"paths": [str(self.projeto)], "reason": motivo})
        with self.assertRaises(VerifyBridgeError):
            self._pedir(*([self.projeto] * (acesso.MAX_PATHS_PER_REQUEST + 1)))
        with self.assertRaises(VerifyBridgeError):
            self.mcp._tool_verify_request_access({"paths": [], "reason": "x"})
        for _ in range(acesso.MAX_PENDING):
            self._pedir(self.projeto)
        with self.assertRaises(VerifyBridgeError):
            self._pedir(self.projeto)

    def test_link_trocado_depois_do_pedido_nao_muda_o_que_foi_liberado(self) -> None:
        alvo = self.dir / "link"
        alvo.symlink_to(self.projeto)
        pedido = self._pedir(alvo)
        self.assertEqual(pedido["paths"], [str(self.projeto)])  # guarda o destino real
        alvo.unlink()
        aws = self.dir / ".aws"
        aws.mkdir()
        alvo.symlink_to(aws)
        acesso.decide(pedido["request_id"], approve=True)
        self.assertEqual(acesso.granted_paths(), (self.projeto,))

    def test_pasta_apagada_antes_da_aprovacao_e_descartada(self) -> None:
        sumida = self.dir / "sumida"
        sumida.mkdir()
        pedido = self._pedir(sumida)
        sumida.rmdir()
        with self.assertRaises(VerifyBridgeError):
            acesso.decide(pedido["request_id"], approve=True)
        self.assertEqual(acesso.granted_paths(), ())
        self.assertEqual(acesso.snapshot()["pending"], [])

    def test_motivo_longo_e_cortado_e_sem_controle(self) -> None:
        pedido = self._pedir(self.projeto, reason="a\x00b\x1b" + "x" * 1000)
        guardado = acesso.snapshot()["pending"][0]["reason"]
        self.assertLessEqual(len(guardado), acesso.MAX_REASON_CHARS)
        self.assertNotIn("\x00", guardado)
        self.assertNotIn("\x1b", guardado)
        self.assertEqual(pedido["status"], "pendente")

    def test_arquivo_corrompido_nao_libera_nada(self) -> None:
        acesso.data_dir().mkdir(parents=True, exist_ok=True)
        acesso.store_path().write_text("{nao e json", encoding="utf-8")
        self.assertEqual(acesso.granted_paths(), ())
        acesso.store_path().write_text(json.dumps({"grants": "x", "pending": [1, None]}), encoding="utf-8")
        self.assertEqual(acesso.snapshot()["grants"], [])

    def test_ferramenta_listada_no_mcp(self) -> None:
        resposta = self.mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        nomes = [t["name"] for t in resposta["result"]["tools"]]
        self.assertIn("verify_request_access", nomes)
        chamada = self.mcp.handle_message({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "verify_request_access",
                       "arguments": {"paths": [str(self.projeto)], "reason": "Ver a entrega"}},
        })
        self.assertFalse(chamada["result"]["isError"])
        self.assertIn("PENDENTE", chamada["result"]["content"][0]["text"])


class TestAprovacaoNaTela(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.server = web.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.cleanup)
        self.addCleanup(self.server.shutdown)
        self.token = self.server.token

    def _req(self, metodo, rota, token=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Verify-Bridge-Token"] = token
        if origin:
            headers["Origin"] = origin
        conn.request(metodo, rota, body="{}" if metodo == "POST" else None, headers=headers)
        resp = conn.getresponse()
        dados = resp.read()
        conn.close()
        return resp.status, json.loads(dados or b"{}")

    def test_sem_senha_nao_ve_nem_aprova(self) -> None:
        pedido = self._pedir(self.projeto)
        rid = pedido["request_id"]
        for token in (None, "", "errada"):
            self.assertEqual(self._req("GET", "/api/access", token)[0], 401)
            for acao in ("approve", "deny", "revoke"):
                self.assertEqual(self._req("POST", f"/api/access/{rid}/{acao}", token)[0], 401)
        status, _ = self._req("POST", f"/api/access/{rid}/approve", self.token, origin="https://site-mau.example")
        self.assertEqual(status, 403)
        self.assertEqual(acesso.granted_paths(), ())

    def test_um_clique_aprova_e_outro_revoga(self) -> None:
        pedido = self._pedir(self.projeto)
        status, dados = self._req("GET", "/api/access", self.token)
        self.assertEqual(status, 200)
        self.assertEqual(dados["pending"][0]["reason"], "Conferir a entrega da pasta do projeto")
        status, dados = self._req("POST", f"/api/access/{pedido['request_id']}/approve", self.token)
        self.assertEqual(status, 200)
        self.assertEqual(dados["pending"], [])
        self.assertEqual(dados["grants"][0]["paths"], [str(self.projeto)])
        self.assertTrue(self._entregar()["approved"])
        status, dados = self._req("POST", f"/api/access/{pedido['request_id']}/revoke", self.token)
        self.assertEqual((status, dados["grants"]), (200, []))
        self.assertEqual(self._req("POST", "/api/access/nao-existe/approve", self.token)[0], 409)
        self.assertEqual(self._req("POST", "/api/access/nao-existe/revoke", self.token)[0], 404)

    def test_recusar_pela_tela(self) -> None:
        pedido = self._pedir(self.projeto)
        status, dados = self._req("POST", f"/api/access/{pedido['request_id']}/deny", self.token)
        self.assertEqual((status, dados["pending"], dados["grants"]), (200, [], []))


if __name__ == "__main__":
    unittest.main()
