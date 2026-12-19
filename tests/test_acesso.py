"""Limite de pastas do MCP e senha por sessao da tela local."""

from __future__ import annotations

import http.client
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from verify_bridge import installer
from verify_bridge.mcp_server import MCPServer
from verify_bridge.models import VerifyBridgeError
from verify_bridge.web import server as web

from ._helpers import APPROVED

REPO = Path(__file__).resolve().parent.parent
VAR = "VERIFY_BRIDGE_ALLOWED_DIRS"


class _Temp(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.projetos = self.dir / "projetos"
        self.clientes = self.dir / "clientes"
        for pasta in (self.projetos, self.clientes):
            pasta.mkdir()
        (self.projetos / "ok.txt").write_text("entrega", encoding="utf-8")
        (self.clientes / "renda.txt").write_text("dado de cliente", encoding="utf-8")


class _Verificadora:
    def __init__(self) -> None:
        self.chamadas = 0

    def verify(self, packet, system_prompt, repair_instruction=None):
        self.chamadas += 1
        return APPROVED if isinstance(APPROVED, str) else json.dumps(APPROVED)


class TestPastasDoMcp(_Temp):
    def _chamar(self, permitidas: str | None, **args):
        verificadora = _Verificadora()
        servidor = MCPServer(verifier_factory=lambda *a, **k: ("fake", verificadora))
        with mock.patch.dict(os.environ):
            os.environ.pop(VAR, None)
            if permitidas is not None:
                os.environ[VAR] = permitidas
            try:
                servidor._tool_verify_delivery({"request": "x", **args})
            except VerifyBridgeError as exc:
                self.assertEqual(verificadora.chamadas, 0)
                return str(exc)
        self.assertEqual(verificadora.chamadas, 1)
        return None

    def _bloqueado(self, permitidas, **args) -> None:
        erro = self._chamar(permitidas, **args)
        self.assertIsNotNone(erro, f"enviou o que devia bloquear: {args}")
        self.assertIn("pastas permitidas", erro)

    def test_dentro_passa_e_fora_e_bloqueado(self) -> None:
        self.assertIsNone(self._chamar(str(self.projetos), deliverable_files=[str(self.projetos / "ok.txt")]))
        fora = str(self.clientes / "renda.txt")
        for campo in ("deliverable_files", "reference_files"):
            args = {campo: [fora]}
            if campo == "reference_files":
                args["deliverable_text"] = "texto"
            with self.subTest(campo):
                self._bloqueado(str(self.projetos), **args)

    def test_agente_nao_amplia_o_limite(self) -> None:
        p = str(self.projetos)
        self._bloqueado(p, base_dir=str(self.clientes), deliverable_files=["renda.txt"])
        self._bloqueado(p, base_dir="/", deliverable_files=[str(self.clientes / "renda.txt")])
        self._bloqueado(p, base_dir=p, deliverable_files=["../clientes/renda.txt"])
        self._bloqueado(p, deliverable_files=[str(self.projetos / ".." / "clientes" / "renda.txt")])
        self._bloqueado(p, allowed_dirs=[str(self.clientes)], deliverable_files=[str(self.clientes / "renda.txt")])

    def test_caminho_citado_dentro_do_pedido_tambem_e_limitado(self) -> None:
        pedido = f"x\n\n## Referencias\n- {self.clientes / 'renda.txt'}"
        self._bloqueado(str(self.projetos), request=pedido, deliverable_text="texto")

    def test_atalho_que_sai_da_pasta_e_bloqueado(self) -> None:
        atalho = self.projetos / "atalho.txt"
        try:
            atalho.symlink_to(self.clientes / "renda.txt")
        except (OSError, NotImplementedError):
            self.skipTest("sistema sem link simbolico")
        self._bloqueado(str(self.projetos), deliverable_files=[str(atalho)])

    def test_pasta_com_nome_parecido_nao_conta(self) -> None:
        irma = self.dir / "projetos-privado"
        irma.mkdir()
        (irma / "a.txt").write_text("a", encoding="utf-8")
        self._bloqueado(str(self.projetos), deliverable_files=[str(irma / "a.txt")])

    def test_sem_lista_nenhum_arquivo_sai_mas_texto_direto_funciona(self) -> None:
        for lista in (None, "", "relativa/qualquer"):
            with self.subTest(lista=lista):
                self._bloqueado(lista, deliverable_files=[str(self.projetos / "ok.txt")])
                self.assertIsNone(self._chamar(lista, deliverable_text="um texto"))

    def test_mais_de_uma_pasta(self) -> None:
        lista = os.pathsep.join((str(self.projetos), str(self.clientes)))
        self.assertIsNone(self._chamar(lista, deliverable_files=[str(self.clientes / "renda.txt")]))

    def test_pasta_pessoal_inteira_e_disco_inteiro_sao_ignorados(self) -> None:
        casa = self.dir / "casa"
        casa.mkdir()
        (casa / "a.txt").write_text("a", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=casa):
            for ampla in (casa, self.dir, Path(self.dir.anchor)):
                with self.subTest(str(ampla)):
                    self._bloqueado(str(ampla), deliverable_files=[str(casa / "a.txt")])

    def test_status_informa_as_pastas(self) -> None:
        servidor = MCPServer(status_checker=lambda **k: [])
        with mock.patch.dict(os.environ, {VAR: str(self.projetos)}):
            dados = servidor._tool_verify_status({})
        self.assertEqual(dados.get("allowed_dirs"), [str(self.projetos)])


class TestInstaladorComPastas(_Temp):
    def _instalar(self, alvo="claude", **kwargs):
        return installer.install_targets(alvo, home_dir=self.dir, repo_root=REPO,
                                         which_fn=lambda _: None, **kwargs)

    def _env(self) -> dict:
        dados = json.loads((self.dir / ".claude.json").read_text(encoding="utf-8"))
        return dados["mcpServers"]["verify-bridge"]["env"]

    def test_grava_preserva_ao_reinstalar_e_troca_quando_pedido(self) -> None:
        self._instalar(allowed_dirs=[str(self.projetos)])
        self.assertEqual(self._env()[VAR], str(self.projetos))
        self._instalar()
        self.assertEqual(self._env()[VAR], str(self.projetos))
        self._instalar(allowed_dirs=[str(self.clientes)])
        self.assertEqual(self._env()[VAR], str(self.clientes))

    def test_codex_grava_e_preserva(self) -> None:
        self._instalar("codex", allowed_dirs=[str(self.projetos)])
        cfg = self.dir / ".codex" / "config.toml"
        primeiro = cfg.read_text(encoding="utf-8")
        self.assertIn(VAR, primeiro)
        self._instalar("codex")
        self.assertEqual(cfg.read_text(encoding="utf-8"), primeiro)

    def test_recusa_pasta_ampla_demais_sem_gravar_nada(self) -> None:
        with mock.patch.object(Path, "home", return_value=self.projetos):
            for ampla in (str(self.projetos), str(self.dir), self.dir.anchor):
                with self.subTest(ampla), self.assertRaises(VerifyBridgeError):
                    self._instalar(allowed_dirs=[ampla])
        self.assertFalse((self.dir / ".claude.json").exists())


class TestSenhaDaTela(unittest.TestCase):
    def setUp(self) -> None:
        self.server = web.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.cleanup)
        self.addCleanup(self.server.shutdown)
        self.token = getattr(self.server, "token", "")
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.sessao = web.RunSession(run_id="abc", workdir=Path(pasta.name))
        (self.sessao.workdir / "x.png").write_bytes(b"png")
        self.sessao.push_event("done", {"ok": True})
        self.server.register_session(self.sessao)

    def _req(self, metodo, rota, token=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Verify-Bridge-Token"] = token
        conn.request(metodo, rota, body=json.dumps(body or {}) if metodo == "POST" else None, headers=headers)
        resp = conn.getresponse()
        # O canal de eventos fica aberto depois do ultimo evento: basta a 1a linha.
        aberto = resp.status == 200 and "/events" in rota
        dados = resp.fp.readline() if aberto else resp.read()
        conn.close()
        return resp.status, dict(resp.getheaders()), dados

    GETS = ("/api/env", "/api/subscriptions", "/api/runs/abc", "/api/runs/abc/events",
            "/api/runs/abc/files/x.png", "/api/runs/nao-existe", "/api/qualquer")
    POSTS = ("/api/preview", "/api/runs", "/api/runs/abc/stop", "/api/runs/abc/reply",
             "/api/subscriptions/claude/login")

    def test_toda_a_api_exige_a_senha_certa(self) -> None:
        with mock.patch.object(web.subscriptions, "start_login") as login, \
             mock.patch.object(web.subscriptions, "check_all_status", return_value=[]):
            for token in (None, "", "errada", "é"):
                for rota in self.GETS:
                    with self.subTest(rota=rota, token=token):
                        self.assertEqual(self._req("GET", rota, token)[0], 401)
                for rota in self.POSTS:
                    with self.subTest(rota=rota, token=token):
                        self.assertEqual(self._req("POST", rota, token)[0], 401)
            login.assert_not_called()
        self.assertFalse(self.sessao.cancel_event.is_set())

    def test_barras_repetidas_nao_contornam_a_senha(self) -> None:
        for rota in ("////api/runs/abc", "////api/env", "//api/env", "/static/../api/env", "/API/env"):
            status, _, dados = self._req("GET", rota)
            self.assertIn(status, (401, 404), rota)
            self.assertNotIn(b"env_keys", dados, rota)
            self.assertNotIn(b"events", dados, rota)

    def test_com_a_senha_funciona(self) -> None:
        self.assertGreaterEqual(len(self.token), 32)
        for rota in ("/api/env", "/api/runs/abc", "/api/runs/abc/events", "/api/runs/abc/files/x.png"):
            self.assertEqual(self._req("GET", rota, self.token)[0], 200, rota)

    def test_senha_no_endereco_so_vale_para_eventos_e_arquivos(self) -> None:
        for rota in ("/api/runs/abc/events", "/api/runs/abc/files/x.png"):
            self.assertEqual(self._req("GET", f"{rota}?t={self.token}")[0], 200, rota)
            self.assertEqual(self._req("GET", f"{rota}?t=errada")[0], 401, rota)
        for rota in ("/api/env", "/api/runs/abc"):
            self.assertEqual(self._req("GET", f"{rota}?t={self.token}")[0], 401, rota)
        self.assertEqual(self._req("POST", f"/api/runs/abc/stop?t={self.token}")[0], 401)

    def _recusa_antes_do_corpo(self, tamanho: int) -> socket.socket:
        """Manda so o cabecalho de um POST sem senha e le a recusa inteira."""
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(conn.close)
        conn.sendall(
            f"POST /api/runs/abc/stop HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {tamanho}\r\n\r\n".encode("ascii")
        )
        dados = b""
        while b"Acesso negado" not in dados or not dados.endswith(b"}"):
            parte = conn.recv(4096)
            self.assertTrue(parte, "conexao fechada antes da resposta completa")
            dados += parte
        self.assertIn(b" 401 ", dados.split(b"\r\n", 1)[0])
        return conn

    def test_recusa_espera_o_corpo_antes_de_fechar(self) -> None:
        # Fechar com corpo por ler faz o Windows derrubar a conexao (WinError 10053)
        # e o navegador perde a resposta.
        conn = self._recusa_antes_do_corpo(2)
        conn.settimeout(0.3)
        with self.assertRaises(TimeoutError):
            conn.recv(1)  # ainda aberta: o servidor espera o corpo
        conn.settimeout(10)
        conn.sendall(b"{}")
        self.assertEqual(conn.recv(1), b"")  # fechamento normal

    def test_corpo_que_nunca_chega_nao_prende_a_tela(self) -> None:
        with mock.patch.object(web, "DISCARD_SECONDS", 0.2):
            conn = self._recusa_antes_do_corpo(1000)
            self.assertEqual(conn.recv(1), b"")
        # Acima do limite, nem espera.
        self.assertEqual(self._recusa_antes_do_corpo(web.MAX_REQUEST_BYTES + 1).recv(1), b"")

    def test_pagina_abre_sem_senha_e_nunca_a_entrega(self) -> None:
        for rota in ("/", "/index.html", "/static/app.js", "/static/style.css"):
            status, headers, dados = self._req("GET", rota)
            self.assertEqual(status, 200, rota)
            self.assertTrue(self.token, "servidor sem senha")
            self.assertNotIn(self.token, dados.decode("utf-8", "replace") + str(headers))

    def test_cada_abertura_tem_senha_nova(self) -> None:
        outro = web.create_server("127.0.0.1", 0)
        self.addCleanup(outro.server_close)
        self.assertNotEqual(getattr(outro, "token", ""), self.token)

    def test_endereco_aberto_leva_a_senha_so_no_fragmento(self) -> None:
        falso = mock.MagicMock()
        falso.server_address = ("127.0.0.1", 8765)
        falso.token = "SEGREDO"
        falso.serve_forever.side_effect = KeyboardInterrupt
        abertos = []

        class Imediato:
            def __init__(self, _t, fn):
                self.fn = fn

            def start(self):
                self.fn()

        with mock.patch.object(web, "create_server", return_value=falso), \
             mock.patch.object(web.threading, "Timer", Imediato), \
             mock.patch.object(web.webbrowser, "open", abertos.append), \
             mock.patch("builtins.print"):
            web.run_ui()
        self.assertEqual(abertos, ["http://127.0.0.1:8765/#t=SEGREDO"])


if __name__ == "__main__":
    unittest.main()
