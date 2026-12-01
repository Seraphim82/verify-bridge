"""Modo Chat: o parecer colado precisa ser a resposta do pedido atual."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from verify_bridge.manual import ManualReply, ManualVerifier
from verify_bridge.models import CreatorSubmission
from verify_bridge.orchestrator import LoopConfig, run_verification_loop

OK = {
    "criterios": [{"id": "C1", "requisito": "Citar Trigo Bom", "peso": "essencial", "atendido": True}],
    "falhas": [],
}


def code_of(prompt: str) -> str:
    return re.search(r"CODIGO DESTE PEDIDO: (VB-[0-9A-F]{8})", prompt).group(1)


class ScriptedChannel:
    """Simula a pessoa: cada resposta e uma funcao do pedido mostrado na tela."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.payloads: list[dict] = []

    def ask(self, role: str, payload: dict) -> ManualReply:
        self.payloads.append(payload)
        if not self.replies:
            raise RuntimeError("sem mais respostas")
        return ManualReply(text=self.replies.pop(0)(payload["prompt"]))


def good(prompt: str) -> str:
    return json.dumps({**OK, "codigo_pedido": code_of(prompt)})


class NoCreator:
    def revise(self, *args):
        raise AssertionError("o criador nao deveria ser chamado")


class ManualCodeTests(unittest.TestCase):
    def _run(self, channel: ScriptedChannel, text: str = "Trigo Bom: pao de todo dia."):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        (base / "slogan.txt").write_text(text, encoding="utf-8")
        submission = CreatorSubmission(
            markdown_text="# Pedido Inicial\nSlogan da padaria Trigo Bom.\n",
            deliverable_files=(base / "slogan.txt",),
            base_dir=base,
        )
        verifier = ManualVerifier(channel=channel, workdir=base, run_id="x")
        return run_verification_loop(submission, verifier, NoCreator(), LoopConfig(max_iterations=1))

    def _assert_asked_again(self, bad_reply) -> None:
        channel = ScriptedChannel(bad_reply, good)
        result = self._run(channel)
        self.assertEqual(len(channel.payloads), 2)
        self.assertEqual(channel.payloads[0]["notice"], "")
        self.assertIn("não foi aceita", channel.payloads[1]["notice"])
        # Mesmo pedido e mesmo codigo, sem gastar rodada.
        self.assertEqual(channel.payloads[0]["prompt"], channel.payloads[1]["prompt"])
        self.assertEqual(len(result.iterations), 1)
        self.assertTrue(result.approved)

    def test_reply_with_current_code_is_accepted(self) -> None:
        channel = ScriptedChannel(good)
        self.assertTrue(self._run(channel).approved)
        self.assertEqual(len(channel.payloads), 1)

    def test_code_in_fenced_reply_ignores_case_and_spaces(self) -> None:
        channel = ScriptedChannel(
            lambda p: "```json\n" + json.dumps({**OK, "codigo_pedido": f" {code_of(p).lower()} "}) + "\n```"
        )
        self.assertTrue(self._run(channel).approved)
        self.assertEqual(len(channel.payloads), 1)

    def test_old_approval_without_code_is_refused(self) -> None:
        self._assert_asked_again(lambda p: json.dumps(OK))

    def test_old_approval_from_another_request_is_refused(self) -> None:
        first = ScriptedChannel(good)
        self._run(first)
        old = good(first.payloads[0]["prompt"])
        self._assert_asked_again(lambda p: old)

    def test_bare_empty_findings_is_refused(self) -> None:
        self._assert_asked_again(lambda p: '{"falhas": []}')

    def test_pasting_the_request_itself_is_refused(self) -> None:
        self._assert_asked_again(lambda p: p)

    def test_plain_text_is_refused(self) -> None:
        self._assert_asked_again(lambda p: "Trigo Bom: pao de verdade.")

    def test_wrong_replies_never_approve(self) -> None:
        channel = ScriptedChannel(*[lambda p: json.dumps(OK)] * 5)
        result = self._run(channel)
        self.assertFalse(result.approved)
        self.assertEqual(len(channel.payloads), 6)

    def test_each_request_gets_a_new_code(self) -> None:
        codes = set()
        for _ in range(3):
            channel = ScriptedChannel(good)
            self._run(channel)
            codes.add(code_of(channel.payloads[0]["prompt"]))
        self.assertEqual(len(codes), 3)


if __name__ == "__main__":
    unittest.main()
