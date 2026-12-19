"""POST recusado le o corpo antes de responder (no Windows, corpo nao lido aborta a conexao)."""

from __future__ import annotations

import io
import unittest

from verify_bridge.web import server as web


class _Cabecalhos(dict):
    def get(self, key, default=None):  # noqa: D401 - igual a email.message
        return super().get(key, default)


def _handler(corpo: bytes, comprimento: str | None, metodo: str = "POST"):
    h = object.__new__(web._RequestHandler)
    h.command = metodo
    h.headers = _Cabecalhos({} if comprimento is None else {"Content-Length": comprimento})
    h.rfile = io.BytesIO(corpo)
    h.close_connection = False
    h._body_consumed = False
    return h


class TestCorpoRecusado(unittest.TestCase):
    def test_corpo_pequeno_e_lido(self) -> None:
        h = _handler(b"{}resto", "2")
        h._discard_unread_body()
        self.assertEqual(h.rfile.tell(), 2)
        self.assertFalse(h.close_connection)
        h._discard_unread_body()  # so uma vez
        self.assertEqual(h.rfile.tell(), 2)

    def test_corpo_grande_ou_invalido_fecha_sem_ler(self) -> None:
        for comprimento in (str(web.DRAIN_LIMIT_BYTES + 1), "abc", "-5"):
            with self.subTest(comprimento=comprimento):
                h = _handler(b"x" * 10, comprimento)
                h._discard_unread_body()
                self.assertEqual(h.rfile.tell(), 0)
                self.assertTrue(h.close_connection)

    def test_sem_corpo_ou_ja_lido_nao_mexe(self) -> None:
        for h in (_handler(b"", None), _handler(b"{}", "2", metodo="GET")):
            h._discard_unread_body()
            self.assertEqual(h.rfile.tell(), 0)
            self.assertFalse(h.close_connection)
        lido = _handler(b"{}", "2")
        lido._body_consumed = True
        lido._discard_unread_body()
        self.assertEqual(lido.rfile.tell(), 0)


if __name__ == "__main__":
    unittest.main()
