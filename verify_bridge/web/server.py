"""Servidor HTTP local com SSE para conectar duas IAs em tempo real."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ..adapters import (
    AnthropicCreator,
    AnthropicVerifier,
    CLICreator,
    CLIVerifier,
    GeminiCreator,
    GeminiVerifier,
    OpenAICompatibleCreator,
    OpenAICompatibleVerifier,
)
from ..endpoints import env_key_allowed
from ..models import (
    ArtifactKind,
    CreatorSubmission,
    IterationRecord,
    LoopResult,
    VerificationPacket,
    VerifyBridgeError,
)
from ..manual import CHAT_URLS, ManualChannel, ManualCreator, ManualVerifier, parse_reply_payload
from ..orchestrator import CreatorAgent, LoopConfig, VerifierAgent, run_verification_loop
from ..packet import render_raw_packet_text
from ..sanitizer import SanitizerConfig, collect_and_sanitize
from .. import access_requests, subscriptions

SUBSCRIPTION_PREFIX = "sub_"
TOKEN_HEADER = "X-Verify-Bridge-Token"
PUBLIC_PATHS = frozenset({"/", "/index.html"})  # alem destes, so /static/ abre sem senha

STATIC_DIR = Path(__file__).resolve().parent / "static"
SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
MAX_REQUEST_BYTES = 25 * 1024 * 1024  # 25 MB para uploads multimodais locais
DISCARD_SECONDS = 5.0  # espera maxima pelo corpo de um pedido ja respondido
SESSION_RETENTION_SECONDS = 30 * 60  # pasta da execucao e apagada 30 min apos terminar
INLINE_RUN_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
MAX_UPLOAD_NAME = 100
STATIC_MIME_MAP: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
}


@dataclass
class RunSession:
    """Estado de uma execucao do loop entre duas IAs."""

    run_id: str
    workdir: Path
    cancel_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    condition: threading.Condition = field(init=False)
    events: list[dict[str, Any]] = field(default_factory=list)
    finished: bool = False
    result: dict[str, Any] | None = None
    channel: ManualChannel | None = None

    def __post_init__(self) -> None:
        self.condition = threading.Condition(self.lock)

    def push_event(self, event_type: str, data: dict[str, Any]) -> None:
        with self.condition:
            self.events.append({"event": event_type, "data": data})
            if event_type == "done":
                self.finished = True
                self.result = data
            self.condition.notify_all()


class VerifyBridgeServer(ThreadingHTTPServer):
    """Servidor HTTP local com registro de sessoes ativas."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        session_retention_seconds: float = SESSION_RETENTION_SECONDS,
    ) -> None:
        super().__init__(server_address, _RequestHandler)
        # Senha desta abertura. Nunca vai dentro de uma pagina ou resposta: so no
        # fragmento do endereco que o proprio programa abre e mostra no Terminal.
        self.token = secrets.token_urlsafe(32)
        self.session_retention_seconds = session_retention_seconds
        self._sessions_lock = threading.Lock()
        self._sessions: dict[str, RunSession] = {}
        self._expiry_timers: dict[str, threading.Timer] = {}

    def handle_error(self, request: Any, client_address: Any) -> None:
        # O navegador fechar a conexao (aba fechada, recarregar) e normal:
        # nao poluir o terminal do usuario com traceback por isso.
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)

    def register_session(self, session: RunSession) -> None:
        with self._sessions_lock:
            self._sessions[session.run_id] = session

    def get_session(self, run_id: str) -> RunSession | None:
        with self._sessions_lock:
            return self._sessions.get(run_id)

    def schedule_session_removal(self, run_id: str) -> None:
        """Apaga a pasta temporaria da execucao algum tempo depois de terminar.

        A espera permite que a tela ainda carregue as imagens das rodadas.
        """
        timer = threading.Timer(self.session_retention_seconds, self.remove_session, (run_id,))
        timer.daemon = True
        with self._sessions_lock:
            if run_id not in self._sessions:
                return
            self._expiry_timers[run_id] = timer
        timer.start()

    def remove_session(self, run_id: str) -> None:
        with self._sessions_lock:
            sess = self._sessions.get(run_id)
            timer = self._expiry_timers.pop(run_id, None)
        if timer is not None:
            timer.cancel()
        if sess is not None:
            sess.cancel_event.set()
            shutil.rmtree(sess.workdir, ignore_errors=True)
        # So sai da lista depois de a pasta ser apagada: quem ve a execucao
        # sumir pode contar que os arquivos temporarios ja foram removidos.
        with self._sessions_lock:
            self._sessions.pop(run_id, None)

    def cleanup(self) -> None:
        with self._sessions_lock:
            run_ids = list(self._sessions)
        for run_id in run_ids:
            self.remove_session(run_id)


class _RequestHandler(BaseHTTPRequestHandler):
    server: VerifyBridgeServer  # type: ignore[assignment]

    def version_string(self) -> str:
        return "VerifyBridge"

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        super().end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Mantem terminal limpo; erros criticos sao enviados via HTTP/SSE.
        return

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _host_is_allowed(self) -> bool:
        """Bloqueia DNS rebinding: so aceita o Host do proprio servidor local."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host in self._allowed_hosts():
            return True
        self._send_json({"error": "Host nao permitido."}, HTTPStatus.FORBIDDEN)
        return False

    def _origin_is_allowed(self) -> bool:
        """Bloqueia CSRF: sites externos nao podem disparar acoes nesta API local.

        Navegadores sempre enviam `Origin` em POST vindo de outro site; clientes
        locais (CLI, testes, curl) normalmente nao enviam e sao aceitos.
        """
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme == "http" and parsed.netloc in self._allowed_hosts():
            return True
        self._send_json({"error": "Origem nao permitida."}, HTTPStatus.FORBIDDEN)
        return False

    def _is_authorized(self, parsed: urllib.parse.ParseResult) -> bool:
        """Exige a senha: no cabecalho ou, so para eventos e arquivos, no endereco."""
        given = self.headers.get(TOKEN_HEADER) or ""
        parts = [p for p in parsed.path.split("/") if p]
        # EventSource, <img> e download nao conseguem enviar cabecalho.
        url_token_ok = (
            self.command == "GET"
            and parts[:2] == ["api", "runs"]
            and ((len(parts) == 4 and parts[3] == "events") or (len(parts) == 5 and parts[3] == "files"))
        )
        if not given and url_token_ok:
            given = urllib.parse.parse_qs(parsed.query).get("t", [""])[0]
        if secrets.compare_digest(given.encode("utf-8", "replace"), self.server.token.encode("ascii")):
            return True
        self._send_json(
            {"error": "Acesso negado. Abra a tela pelo endereço completo mostrado no Terminal."},
            HTTPStatus.UNAUTHORIZED,
        )
        return False

    def do_GET(self) -> None:
        if not self._host_is_allowed():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # Negado por padrao: tudo que nao e a pagina ou arquivo estatico pede senha.
        if not (path in PUBLIC_PATHS or path.startswith("/static/")) and not self._is_authorized(parsed):
            return

        if path in PUBLIC_PATHS:
            self._serve_static_file(STATIC_DIR / "index.html")
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            target = (STATIC_DIR / rel).resolve()
            if target.parent == STATIC_DIR.resolve() and target.is_file():
                self._serve_static_file(target)
                return
            self._send_json({"error": "Arquivo estatico nao encontrado."}, HTTPStatus.NOT_FOUND)
            return

        if path == "/api/env":
            self._send_json(
                {
                    "env_keys": {
                        "gemini": bool(os.environ.get("GEMINI_API_KEY")),
                        "openai": bool(os.environ.get("OPENAI_API_KEY")),
                        "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                    },
                    "defaults": {
                        "gemini": {"model": "gemini-2.5-flash", "base_url": ""},
                        "openai": {
                            "model": "gpt-4o-mini",
                            "base_url": "https://api.openai.com/v1/chat/completions",
                        },
                        "anthropic": {"model": "claude-sonnet-5-5", "base_url": ""},
                    },
                }
            )
            return

        if path == "/api/subscriptions":
            refresh = "refresh=1" in (parsed.query or "")
            self._send_json(
                {
                    "tools": subscriptions.check_all_status(use_cache=not refresh),
                    "chats": [
                        {"id": k, "url": v} for k, v in CHAT_URLS.items()
                    ],
                }
            )
            return

        if path == "/api/access":
            self._send_json(_access_view())
            return

        # /api/runs/<id> , /api/runs/<id>/events , /api/runs/<id>/files/<name>
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "runs":
            run_id = parts[2]
            session = self.server.get_session(run_id)
            if session is None:
                self._send_json({"error": "Execucao nao encontrada."}, HTTPStatus.NOT_FOUND)
                return

            if len(parts) == 3:
                with session.lock:
                    self._send_json(
                        {
                            "run_id": run_id,
                            "finished": session.finished,
                            "events": list(session.events),
                            "result": session.result,
                        }
                    )
                return

            if len(parts) == 4 and parts[3] == "events":
                self._serve_sse(session)
                return

            if len(parts) == 5 and parts[3] == "files":
                filename = Path(urllib.parse.unquote(parts[4])).name
                target = (session.workdir / filename).resolve()
                if target.parent == session.workdir.resolve() and target.is_file():
                    self._serve_run_file(target)
                    return
                self._send_json({"error": "Arquivo nao encontrado."}, HTTPStatus.NOT_FOUND)
                return

        self._send_json({"error": "Rota nao encontrada."}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        try:
            self._body_left = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._body_left = 0
        try:
            self._route_post()
        finally:
            self._discard_body()

    def _discard_body(self) -> None:
        """Le e joga fora o corpo que a rota nao usou (ex.: senha errada).

        Fechar a conexao com dados por ler faz o Windows derruba-la, e o navegador
        perde a resposta. Tem limite de tamanho e de tempo.
        """
        if self._body_left > MAX_REQUEST_BYTES:
            return
        deadline = time.monotonic() + DISCARD_SECONDS
        try:
            while self._body_left > 0 and (wait := deadline - time.monotonic()) > 0:
                self.connection.settimeout(wait)
                chunk = self.rfile.read1(min(self._body_left, 65536))
                if not chunk:
                    return
                self._body_left -= len(chunk)
        except OSError:
            return  # cliente lento ou que desistiu

    def _route_post(self) -> None:
        if not self._host_is_allowed() or not self._origin_is_allowed():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._is_authorized(parsed):
            return

        if path == "/api/preview":
            body = self._read_json_body()
            if body is None:
                return
            self._handle_preview(body)
            return

        if path == "/api/runs":
            body = self._read_json_body()
            if body is None:
                return
            self._handle_start_run(body)
            return

        parts = [p for p in path.split("/") if p]
        if len(parts) == 4 and parts[:2] == ["api", "access"] and parts[3] in ("approve", "deny", "revoke"):
            # So a tela com a senha chega aqui: a IA pede pelo MCP, o dono decide.
            try:
                if parts[3] == "revoke":
                    if not access_requests.revoke(parts[2]):
                        self._send_json({"error": "Liberacao nao encontrada."}, HTTPStatus.NOT_FOUND)
                        return
                else:
                    access_requests.decide(parts[2], approve=parts[3] == "approve")
            except VerifyBridgeError as exc:
                self._send_json({"error": str(exc), **_access_view()}, HTTPStatus.CONFLICT)
                return
            self._send_json(_access_view())
            return

        if len(parts) == 4 and parts[:2] == ["api", "subscriptions"] and parts[3] == "login":
            try:
                info = subscriptions.start_login(parts[2])
            except VerifyBridgeError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json(info)
            return

        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "reply":
            session = self.server.get_session(parts[2])
            if session is None or session.channel is None:
                self._send_json({"error": "Execucao nao encontrada."}, HTTPStatus.NOT_FOUND)
                return
            body = self._read_json_body()
            if body is None:
                return
            try:
                reply = parse_reply_payload(body)
            except VerifyBridgeError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            if not session.channel.submit(str(body.get("request_id") or ""), reply):
                self._send_json(
                    {"error": "Nenhum pedido aguardando resposta (ou ja respondido)."},
                    HTTPStatus.CONFLICT,
                )
                return
            session.push_event("input_received", {"request_id": body.get("request_id")})
            self._send_json({"accepted": True})
            return

        if len(parts) == 4 and parts[0] == "api" and parts[1] == "runs" and parts[3] == "stop":
            session = self.server.get_session(parts[2])
            if session is None:
                self._send_json({"error": "Execucao nao encontrada."}, HTTPStatus.NOT_FOUND)
                return
            session.cancel_event.set()
            session.push_event(
                "status",
                {
                    "phase": "cancelling",
                    "iteration": 0,
                    "message": "Parada solicitada pelo usuario...",
                },
            )
            self._send_json({"stopped": True, "run_id": parts[2]})
            return

        self._send_json({"error": "Rota nao encontrada."}, HTTPStatus.NOT_FOUND)

    def _handle_preview(self, body: dict[str, Any]) -> None:
        with tempfile.TemporaryDirectory(prefix="vb-preview-") as tmp:
            workdir = Path(tmp)
            try:
                submission, cfg = _build_submission_from_payload(body, workdir)
                packet, audit = collect_and_sanitize(submission, config=cfg)
            except VerifyBridgeError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json(
                {
                    "raw_packet_text": render_raw_packet_text(packet),
                    "packet": packet.to_dict(),
                    "sanitization": audit.to_dict(),
                }
            )

    def _handle_start_run(self, body: dict[str, Any]) -> None:
        run_id = uuid.uuid4().hex[:12]
        workdir = Path(tempfile.mkdtemp(prefix=f"vb-run-{run_id}-"))
        cancel_event = threading.Event()
        session = RunSession(run_id=run_id, workdir=workdir, cancel_event=cancel_event)
        session.channel = ManualChannel(
            lambda payload: session.push_event("awaiting_input", payload),
            cancel_event=cancel_event,
        )

        try:
            submission, sanitizer_cfg = _build_submission_from_payload(body, workdir)
            # Valida entrada rapidamente antes de iniciar a thread
            collect_and_sanitize(submission, config=sanitizer_cfg)

            creator_cfg = body.get("creator") if isinstance(body.get("creator"), dict) else {}
            verifier_cfg = body.get("verifier") if isinstance(body.get("verifier"), dict) else {}

            max_iterations = max(1, min(15, int(body.get("max_iterations", 5))))
            stagnation_limit = max(1, min(10, int(body.get("stagnation_limit", 2))))
            include_acceptable = bool(body.get("include_acceptable", False))

            verifier, creator = _build_agent_pair(
                creator_cfg=creator_cfg,
                verifier_cfg=verifier_cfg,
                workdir=workdir,
                submission=submission,
                cancel_event=cancel_event,
                channel=session.channel,
                run_id=run_id,
            )
        except (VerifyBridgeError, ValueError, TypeError) as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        self.server.register_session(session)

        def worker() -> None:
            def on_status(phase: str, iteration: int, message: str) -> None:
                session.push_event(
                    "status",
                    {"phase": phase, "iteration": iteration, "message": message},
                )

            def on_iteration(rec: IterationRecord) -> None:
                previews = _snapshot_artifacts(rec.packet, session.workdir, run_id, rec.iteration)
                session.push_event(
                    "iteration",
                    {
                        "iteracao": rec.iteration,
                        "raw_packet_text": render_raw_packet_text(rec.packet),
                        "pacote": rec.packet.to_dict(),
                        "sanitizacao": rec.sanitization.to_dict(),
                        "relatorio": rec.report.to_dict() if rec.report else None,
                        "prompt_correcao": (
                            rec.correction_prompt.prompt_text if rec.correction_prompt else None
                        ),
                        "erro": rec.error,
                        "previews": previews,
                    },
                )

            cfg = LoopConfig(
                max_iterations=max_iterations,
                stagnation_limit=stagnation_limit,
                include_acceptable_in_prompt=include_acceptable,
                sanitizer=sanitizer_cfg,
                on_iteration=on_iteration,
                on_status=on_status,
                cancel_event=session.cancel_event,
            )
            try:
                result: LoopResult = run_verification_loop(
                    submission, verifier, creator, config=cfg
                )
                session.push_event("done", result.to_dict())
            except Exception as exc:  # noqa: BLE001
                # Garante que a tela nunca fica presa esperando um 'done' que nao vem.
                session.push_event(
                    "done",
                    {
                        "aprovado": False,
                        "motivo_parada": "erro_interno",
                        "total_iteracoes": 0,
                        "erro": f"Falha interna na execucao: {exc}",
                    },
                )
            finally:
                self.server.schedule_session_removal(run_id)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        self._send_json({"run_id": run_id}, HTTPStatus.ACCEPTED)

    def _serve_sse(self, session: RunSession) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        idx = 0
        try:
            while True:
                with session.condition:
                    while idx >= len(session.events) and not session.finished:
                        session.condition.wait(timeout=15.0)
                        if idx >= len(session.events) and not session.finished:
                            # Keep-alive comment
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                    batch = session.events[idx:]
                    idx = len(session.events)
                    done = session.finished

                for item in batch:
                    payload = json.dumps(item["data"], ensure_ascii=False)
                    frame = f"event: {item['event']}\ndata: {payload}\n\n".encode("utf-8")
                    self.wfile.write(frame)
                self.wfile.flush()

                if done and idx >= len(session.events):
                    break
        except (BrokenPipeError, ConnectionResetError):
            return

    def _read_json_body(self) -> dict[str, Any] | None:
        # Exigir application/json forca preflight CORS em pedidos de outros sites
        # (que este servidor nunca autoriza), fechando o envio via text/plain.
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json(
                {"error": "Content-Type deve ser application/json."},
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            )
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Content-Length invalido."}, HTTPStatus.BAD_REQUEST)
            return None
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._send_json(
                {"error": "Corpo da requisicao vazio ou acima do limite permitido."},
                HTTPStatus.BAD_REQUEST,
            )
            return None
        self._body_left = 0
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "JSON invalido no corpo."}, HTTPStatus.BAD_REQUEST)
            return None
        if not isinstance(data, dict):
            self._send_json({"error": "Esperado objeto JSON."}, HTTPStatus.BAD_REQUEST)
            return None
        return data

    def _serve_static_file(self, path: Path) -> None:
        content = path.read_bytes()
        mime = STATIC_MIME_MAP.get(path.suffix.lower())
        if mime is None:
            guessed = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            mime = (
                f"{guessed}; charset=utf-8"
                if guessed.startswith("text/") or guessed == "application/javascript"
                else guessed
            )
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def _serve_run_file(self, path: Path) -> None:
        """Arquivos de execucao vem de fora: so imagens abrem; o resto e download."""
        if path.suffix.lower() in INLINE_RUN_SUFFIXES:
            self._serve_static_file(path)
            return
        content = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{_safe_name(path.name, "arquivo")}"')
        # Segunda politica: o navegador aplica a mais restritiva.
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def _access_view() -> dict[str, Any]:
    data = access_requests.snapshot()
    keys = ("id", "paths", "reason", "requester", "created_at", "approved_at", "expires_at")
    return {
        "pending": [{k: item.get(k) for k in keys if k in item} for item in data["pending"]],
        "grants": [{k: item.get(k) for k in keys if k in item} for item in data["grants"]],
        "grant_hours": access_requests.GRANT_SECONDS // 3600,
    }


def _safe_name(name: str, fallback: str) -> str:
    base = Path(name).name.strip()
    cleaned = SAFE_FILENAME_RE.sub("_", base).lstrip(".")
    if len(cleaned) > MAX_UPLOAD_NAME:
        suffix = Path(cleaned).suffix[:16]
        cleaned = cleaned[: MAX_UPLOAD_NAME - len(suffix)] + suffix
    return cleaned or fallback


def _write_uploaded_files(
    items: Any,
    workdir: Path,
    prefix: str,
) -> tuple[Path, ...]:
    if not isinstance(items, list):
        return ()
    written: list[Path] = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        raw_name = str(item.get("name") or f"{prefix}_{idx}.bin")
        b64 = str(item.get("data_b64") or "")
        if not b64:
            continue
        # Remove prefixo data:...;base64, se vier do FileReader do navegador
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            blob = base64.b64decode(b64)
        except Exception as exc:  # noqa: BLE001
            raise VerifyBridgeError(f"Arquivo '{raw_name}' com Base64 invalido.") from exc

        safe = _safe_name(raw_name, f"{prefix}_{idx}")
        target = workdir / f"{prefix}_{idx}_{safe}"
        target.write_bytes(blob)
        written.append(target)
    return tuple(written)


def _build_submission_from_payload(
    body: dict[str, Any],
    workdir: Path,
) -> tuple[CreatorSubmission, SanitizerConfig]:
    markdown = str(body.get("markdown") or "")
    refs = _write_uploaded_files(body.get("reference_files"), workdir, "ref")
    outs = _write_uploaded_files(body.get("deliverable_files"), workdir, "out")
    allow_structured = bool(body.get("allow_structured", False))
    sub = CreatorSubmission(
        markdown_text=markdown,
        reference_files=refs,
        deliverable_files=outs,
        base_dir=workdir,
    )
    # Na interface web o MD vem do navegador: caminhos citados nele so podem
    # apontar para arquivos enviados (dentro do workdir), nunca para o disco local.
    return sub, SanitizerConfig(
        allow_structured_outputs=allow_structured,
        confine_to_base_dir=True,
    )


def _snapshot_artifacts(
    packet: VerificationPacket,
    workdir: Path,
    run_id: str,
    iteration: int,
) -> list[dict[str, Any]]:
    """Salva copia versionada dos artefatos de cada rodada para preview na UI."""
    previews: list[dict[str, Any]] = []
    for art in packet.artifacts:
        info: dict[str, Any] = {
            "label": art.label,
            "role": art.role.value,
            "kind": art.kind.value,
            "metadata": art.metadata_line,
        }
        if art.kind is ArtifactKind.IMAGE:
            snap_name = f"snap_r{iteration}_{art.label}{art.path.suffix.lower()}"
            (workdir / snap_name).write_bytes(art.read_bytes())
            info["url"] = f"/api/runs/{run_id}/files/{snap_name}"
        elif art.kind is ArtifactKind.TEXT and art.text_excerpt:
            info["text"] = art.text_excerpt[:2000]
        previews.append(info)
    return previews


def _build_agent_pair(
    *,
    creator_cfg: dict[str, Any],
    verifier_cfg: dict[str, Any],
    workdir: Path,
    submission: CreatorSubmission,
    cancel_event: threading.Event | None = None,
    channel: ManualChannel | None = None,
    run_id: str = "",
) -> tuple[VerifierAgent, CreatorAgent]:
    if not str(verifier_cfg.get("provider") or "").strip():
        raise VerifyBridgeError("Escolha a IA 2 (Verificadora).")
    if not str(creator_cfg.get("provider") or "").strip():
        raise VerifyBridgeError("Escolha a IA 1 (Criadora).")

    verifier = _make_special_agent("verifier", verifier_cfg, workdir, cancel_event, channel, run_id)
    if verifier is None:
        verifier = _make_verifier_from_cfg(verifier_cfg, cancel_event)
    creator = _make_special_agent("creator", creator_cfg, workdir, cancel_event, channel, run_id)
    if creator is None:
        creator = _make_creator_from_cfg(creator_cfg, workdir, submission, cancel_event)
    return verifier, creator  # type: ignore[return-value]


def _make_special_agent(
    role: str,
    cfg: dict[str, Any],
    workdir: Path,
    cancel_event: threading.Event | None,
    channel: ManualChannel | None,
    run_id: str,
) -> VerifierAgent | CreatorAgent | None:
    """Agentes por assinatura (`sub_<ferramenta>`) e Modo Chat (`chat`)."""
    prov = str(cfg.get("provider") or "").lower()
    model = str(cfg.get("model") or "").strip()

    if prov.startswith(SUBSCRIPTION_PREFIX):
        tool_id = prov[len(SUBSCRIPTION_PREFIX):]
        subscriptions.get_tool(tool_id)  # valida
        if role == "verifier":
            return subscriptions.SubscriptionVerifier(
                tool_id=tool_id, model=model, cancel_event=cancel_event
            )
        return subscriptions.SubscriptionCreator(
            tool_id=tool_id, workdir=workdir, model=model, cancel_event=cancel_event
        )

    if prov == "chat":
        if channel is None:
            raise VerifyBridgeError("Modo Chat indisponivel nesta execucao.")
        chat = str(cfg.get("chat") or "claude").lower()
        if chat not in CHAT_URLS:
            raise VerifyBridgeError(f"Chat invalido: {chat}")
        if role == "verifier":
            return ManualVerifier(channel=channel, workdir=workdir, run_id=run_id, chat=chat)
        return ManualCreator(channel=channel, workdir=workdir, run_id=run_id, chat=chat)

    return None


def _make_verifier_from_cfg(
    cfg: dict[str, Any],
    cancel_event: threading.Event | None = None,
) -> VerifierAgent:
    prov = str(cfg.get("provider") or "").lower()
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip() or None
    base_url = str(cfg.get("base_url") or "").strip()
    cli_cmd = str(cfg.get("cli_cmd") or "").strip()

    if prov == "gemini":
        return GeminiVerifier(
            use_env_key=env_key_allowed("gemini", base_url),
            model=model or "gemini-2.5-flash",
            api_key=api_key,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta/models",
        )
    if prov == "openai":
        return OpenAICompatibleVerifier(
            use_env_key=env_key_allowed("openai", base_url),
            model=model or "gpt-4o-mini",
            api_key=api_key,
            base_url=base_url or "https://api.openai.com/v1/chat/completions",
        )
    if prov == "anthropic":
        return AnthropicVerifier(
            use_env_key=env_key_allowed("anthropic", base_url),
            model=model or "claude-sonnet-5-5",
            api_key=api_key,
            base_url=base_url or "https://api.anthropic.com/v1/messages",
        )
    if prov == "cli":
        if not cli_cmd:
            raise VerifyBridgeError("Informe o comando CLI do Agente Verificador.")
        return CLIVerifier(command=cli_cmd, cancel_event=cancel_event)
    raise VerifyBridgeError(f"Provedor do verificador invalido: {prov}")


def _make_creator_from_cfg(
    cfg: dict[str, Any],
    workdir: Path,
    submission: CreatorSubmission,
    cancel_event: threading.Event | None = None,
) -> CreatorAgent:
    prov = str(cfg.get("provider") or "").lower()
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip() or None
    base_url = str(cfg.get("base_url") or "").strip()
    cli_cmd = str(cfg.get("cli_cmd") or "").strip()
    sys_prompt = str(cfg.get("system_prompt") or "").strip()

    if prov == "gemini":
        return GeminiCreator(
            use_env_key=env_key_allowed("gemini", base_url),
            model=model or "gemini-2.5-flash",
            api_key=api_key,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta/models",
            output_dir=workdir,
            **({"system_prompt": sys_prompt} if sys_prompt else {}),
        )
    if prov == "openai":
        return OpenAICompatibleCreator(
            use_env_key=env_key_allowed("openai", base_url),
            model=model or "gpt-4o-mini",
            api_key=api_key,
            base_url=base_url or "https://api.openai.com/v1/chat/completions",
            output_dir=workdir,
            **({"system_prompt": sys_prompt} if sys_prompt else {}),
        )
    if prov == "anthropic":
        return AnthropicCreator(
            use_env_key=env_key_allowed("anthropic", base_url),
            model=model or "claude-sonnet-5-5",
            api_key=api_key,
            base_url=base_url or "https://api.anthropic.com/v1/messages",
            output_dir=workdir,
            **({"system_prompt": sys_prompt} if sys_prompt else {}),
        )
    if prov == "cli":
        if not cli_cmd:
            raise VerifyBridgeError("Informe o comando CLI do Agente Criador.")
        return CLICreator(command=cli_cmd, workdir=workdir, cancel_event=cancel_event)
    raise VerifyBridgeError(f"Provedor do criador invalido: {prov}")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    session_retention_seconds: float = SESSION_RETENTION_SECONDS,
) -> VerifyBridgeServer:
    """Cria instancia do servidor local sem iniciar o loop de bloqueio."""
    return VerifyBridgeServer(
        (host, port),
        session_retention_seconds=session_retention_seconds,
    )


def run_ui(host: str = "127.0.0.1", port: int = 8765, *, open_browser: bool = True) -> int:
    """Inicia a interface web local e abre automaticamente no navegador."""
    chosen_port = port
    server: VerifyBridgeServer | None = None
    for candidate in (port, 0):
        try:
            server = create_server(host, candidate)
            chosen_port = server.server_address[1]
            break
        except OSError:
            continue

    if server is None:
        raise RuntimeError("Nao foi possivel iniciar o servidor local.")

    # Depois do '#', o navegador nao envia o trecho ao servidor.
    url = f"http://{host}:{chosen_port}/#t={server.token}"
    print(f"Verify Bridge aberto em: {url}")
    print("Use o endereco completo acima. Ele vale so enquanto esta janela estiver aberta; nao compartilhe.")
    print("Pressione Ctrl+C para encerrar.")
    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando Verify Bridge...")
    finally:
        server.cleanup()
        server.server_close()
    return 0
