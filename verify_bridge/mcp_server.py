"""Servidor MCP (Model Context Protocol) via stdio para o verify-bridge.

Permite que o agente Criador — dentro da conversa viva do usuario, mantendo
100% do contexto, historico e arquivos do projeto — acione o verify-bridge
como uma ferramenta nativa.

O verify-bridge sanitiza o pedido e as entregas, abre uma conversa 100% NOVA
e CEGA na IA Verificadora (assinatura sem API ou API HTTP), aplica a rubrica
deterministica e devolve o parecer e o prompt de correcao diretamente na
conversa ativa do Criador.

Implementado apenas com a biblioteca padrao do Python (zero dependencias).
Suporta enquadramento NDJSON (uma mensagem JSON por linha) e headers
Content-Length (LSP/MCP), respondendo no mesmo formato usado pelo cliente.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Callable

from . import access_requests, subscriptions
from .adapters import (
    AnthropicVerifier,
    GeminiVerifier,
    OpenAICompatibleVerifier,
)
from .allowed_dirs import owner_allowed_dirs
from .code_excerpts import MAX_EXCERPTS, MAX_LINES_PER_EXCERPT, CodeExcerptRequest
from .endpoints import ALLOWED_HOSTS_ENV, agent_url_allowed, env_key_allowed
from .models import (
    AdapterError,
    ArtifactKind,
    CreatorSubmission,
    LoopStopReason,
    VerifyBridgeError,
)
from .orchestrator import VerifierAgent, verify_once
from .sanitizer import SanitizerConfig, collect_and_sanitize

SERVER_NAME = "verify-bridge"
SERVER_VERSION = "0.5.0"
MAX_MESSAGE_BYTES = 10 * 1024 * 1024
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

# Mapeamento de apelidos comuns para o identificador canonico do provedor.
VERIFIER_ALIASES: dict[str, str] = {
    "claude": "sub_claude",
    "claude-code": "sub_claude",
    "sub_claude": "sub_claude",
    "antigravity": "sub_antigravity",
    "agy": "sub_antigravity",
    "google": "sub_antigravity",
    "sub_antigravity": "sub_antigravity",
    "codex": "sub_codex",
    "chatgpt": "sub_codex",
    "sub_codex": "sub_codex",
    "gemini": "gemini",
    "gemini_api": "gemini",
    "openai": "openai",
    "openai_api": "openai",
    "anthropic": "anthropic",
    "anthropic_api": "anthropic",
}

# Familia de cada provedor (usada por exclude_verifier para evitar auto-verificacao).
PROVIDER_FAMILY: dict[str, str] = {
    "sub_claude": "anthropic",
    "anthropic": "anthropic",
    "sub_antigravity": "google",
    "gemini": "google",
    "sub_codex": "openai",
    "openai": "openai",
}

FAMILY_ALIASES: dict[str, str] = {
    "claude": "anthropic",
    "sub_claude": "anthropic",
    "anthropic": "anthropic",
    "antigravity": "google",
    "agy": "google",
    "sub_antigravity": "google",
    "gemini": "google",
    "google": "google",
    "codex": "openai",
    "chatgpt": "openai",
    "sub_codex": "openai",
    "openai": "openai",
}

AUTO_SUBSCRIPTION_ORDER = ("sub_claude", "sub_antigravity", "sub_codex")
AUTO_API_ORDER = (
    ("gemini", "GEMINI_API_KEY"),
    ("anthropic", "ANTHROPIC_API_KEY"),
    ("openai", "OPENAI_API_KEY"),
)


@dataclass
class _SessionState:
    iteration: int = 0
    last_signature: tuple[str, ...] | None = None
    same_signature_streak: int = 0


class SessionTracker:
    """Rastreia rodadas e estagnacao por sessao enquanto o Criador itera."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, _SessionState] = {}

    def reset(self, session_id: str | None = None) -> list[str]:
        with self._lock:
            if session_id is None:
                cleared = sorted(self._sessions.keys())
                self._sessions.clear()
                return cleared
            existed = session_id in self._sessions
            self._sessions.pop(session_id, None)
            return [session_id] if existed else []

    def next_iteration(self, session_id: str, *, reset: bool = False) -> int:
        with self._lock:
            if reset or session_id not in self._sessions:
                self._sessions[session_id] = _SessionState()
            return self._sessions[session_id].iteration + 1

    def record(
        self,
        session_id: str,
        *,
        approved: bool,
        blocking_signature: tuple[str, ...],
        max_iterations: int,
        stagnation_limit: int,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._sessions.setdefault(session_id, _SessionState())
            state.iteration += 1
            iteration = state.iteration

            if approved:
                state.last_signature = None
                state.same_signature_streak = 0
                return {
                    "iteration": iteration,
                    "same_signature_streak": 0,
                    "stagnated": False,
                    "reached_max_iterations": False,
                    "should_stop": True,
                    "stop_reason": LoopStopReason.APPROVED.value,
                }

            if blocking_signature and blocking_signature == state.last_signature:
                state.same_signature_streak += 1
            else:
                state.last_signature = blocking_signature
                state.same_signature_streak = 1

            stagnated = state.same_signature_streak >= stagnation_limit
            reached_max = iteration >= max_iterations

            if stagnated:
                stop_reason: str | None = LoopStopReason.STAGNATED.value
            elif reached_max:
                stop_reason = LoopStopReason.MAX_ITERATIONS.value
            else:
                stop_reason = None

            return {
                "iteration": iteration,
                "same_signature_streak": state.same_signature_streak,
                "stagnated": stagnated,
                "reached_max_iterations": reached_max,
                "should_stop": stagnated or reached_max,
                "stop_reason": stop_reason,
            }


def _normalize_family(value: str | None) -> str | None:
    if not value:
        return None
    key = value.strip().lower()
    return FAMILY_ALIASES.get(key)


def _available_verifiers(
    *,
    refresh: bool = False,
    status_checker: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    checker = status_checker or subscriptions.check_all_status
    sub_tools = checker(use_cache=not refresh)
    ready_subs: list[str] = []
    for item in sub_tools:
        if item.get("installed") and item.get("logged_in"):
            ready_subs.append(f"sub_{item['id']}")

    env_apis: dict[str, bool] = {
        provider: bool(os.environ.get(env_var))
        for provider, env_var in AUTO_API_ORDER
    }
    ready_apis = [p for p, ok in env_apis.items() if ok]
    return {
        "subscriptions": sub_tools,
        "env_apis": env_apis,
        "ready_verifiers": ready_subs + ready_apis,
    }


def resolve_verifier(
    verifier_name: str | None = None,
    *,
    model: str = "",
    base_url: str = "",
    exclude_verifier: str | None = None,
    status_checker: Callable[..., list[dict[str, Any]]] | None = None,
) -> tuple[str, VerifierAgent]:
    """Resolve o conector verificador (explicito ou auto-selecionado sem auto-verificacao)."""
    raw = (verifier_name or "auto").strip().lower()

    if raw == "cli":
        raise VerifyBridgeError(
            "Provedor 'cli' arbitrario nao e permitido via MCP por seguranca. "
            "Use uma assinatura (sub_claude, sub_antigravity, sub_codex) ou API (gemini, anthropic, openai)."
        )

    if raw in ("", "auto"):
        excluded_family = _normalize_family(exclude_verifier)
        status = _available_verifiers(refresh=False, status_checker=status_checker)
        ready = list(status["ready_verifiers"])
        if not ready:
            raise AdapterError(
                "Nenhum verificador pronto encontrado. Faca login em uma assinatura "
                "(claude, agy ou codex) ou configure GEMINI_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY."
            )
        # Prioriza um verificador de OUTRA familia de IA para evitar auto-verificacao.
        different_family = [
            p for p in ready if excluded_family is None or PROVIDER_FAMILY.get(p) != excluded_family
        ]
        chosen = different_family[0] if different_family else ready[0]
        return chosen, _build_verifier_instance(chosen, model=model, base_url=base_url)

    canonical = VERIFIER_ALIASES.get(raw)
    if canonical is None:
        valid = ", ".join(sorted({"auto", "sub_claude", "sub_antigravity", "sub_codex", "gemini", "anthropic", "openai"}))
        raise VerifyBridgeError(f"Verificador desconhecido: '{verifier_name}'. Opcoes: {valid}.")

    return canonical, _build_verifier_instance(canonical, model=model, base_url=base_url)


def _build_verifier_instance(provider: str, *, model: str = "", base_url: str = "") -> VerifierAgent:
    if base_url and not provider.startswith("sub_") and not agent_url_allowed(provider, base_url):
        raise VerifyBridgeError(
            "base_url recusado por seguranca. Via MCP so vale o endereco oficial, um endereco local "
            f"ou um host que o dono da maquina liberar em {ALLOWED_HOSTS_ENV}."
        )
    use_env_key = env_key_allowed(provider, base_url)
    if provider.startswith("sub_"):
        return subscriptions.SubscriptionVerifier(
            tool_id=provider[len("sub_") :],
            model=model,
        )
    if provider == "gemini":
        return GeminiVerifier(
            model=model or "gemini-2.5-flash",
            use_env_key=use_env_key,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta/models",
        )
    if provider == "anthropic":
        return AnthropicVerifier(
            model=model or "claude-sonnet-5-5",
            use_env_key=use_env_key,
            base_url=base_url or "https://api.anthropic.com/v1/messages",
        )
    if provider == "openai":
        return OpenAICompatibleVerifier(
            model=model or "gpt-4o-mini",
            use_env_key=use_env_key,
            base_url=base_url or "https://api.openai.com/v1/chat/completions",
        )
    raise VerifyBridgeError(f"Verificador nao suportado: {provider}")


def _build_submission_markdown(request: str, criteria: list[str] | None) -> str:
    parts = ["## Pedido inicial", request.strip()]
    clean_criteria = [c.strip() for c in (criteria or []) if isinstance(c, str) and c.strip()]
    if clean_criteria:
        parts.append("")
        parts.append("## Criterios")
        for item in clean_criteria:
            parts.append(f"- {item}")
    return "\n".join(parts) + "\n"


def _arg_bool(args: dict[str, Any], name: str) -> bool:
    value = args.get(name, False)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise VerifyBridgeError(f"Campo '{name}' deve ser true ou false.")
    return value


def _arg_int(args: dict[str, Any], name: str, default: int, maximum: int) -> int:
    value = args.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise VerifyBridgeError(f"Campo '{name}' deve ser um inteiro de 1 a {maximum}.")
    return value


def _coerce_path_list(value: Any, field_name: str) -> list[Path]:
    if value is None:
        return []
    if isinstance(value, str):
        return [Path(value)] if value.strip() else []
    if not isinstance(value, list):
        raise VerifyBridgeError(f"Campo '{field_name}' deve ser uma lista de caminhos de arquivo.")
    out: list[Path] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise VerifyBridgeError(f"Cada item de '{field_name}' deve ser um caminho de arquivo nao vazio.")
        out.append(Path(item.strip()))
    return out


def _coerce_excerpts(value: Any) -> tuple[CodeExcerptRequest, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise VerifyBridgeError("Campo 'code_excerpts' deve ser uma lista de trechos.")
    if len(value) > MAX_EXCERPTS:
        raise VerifyBridgeError(f"No maximo {MAX_EXCERPTS} trechos de codigo por rodada.")
    out: list[CodeExcerptRequest] = []
    allowed = {"path", "start_line", "end_line", "criterion"}
    for item in value:
        if not isinstance(item, dict) or set(item) - allowed:
            raise VerifyBridgeError(
                "Cada trecho deve ter so 'path', 'start_line', 'end_line' e 'criterion' (sem texto livre)."
            )
        path = item.get("path")
        criterion = item.get("criterion")
        if not isinstance(path, str) or not path.strip():
            raise VerifyBridgeError("Trecho sem 'path'.")
        if not isinstance(criterion, str) or not criterion.strip():
            raise VerifyBridgeError("Trecho sem 'criterion' (ex.: 'E1').")
        start = _arg_int(item, "start_line", 0, 10_000_000)
        end = _arg_int(item, "end_line", 0, 10_000_000)
        out.append(CodeExcerptRequest(Path(path.strip()).expanduser(), start, end, criterion.strip()))
    return tuple(out)


def _active_allowed_dirs() -> tuple[Path, ...]:
    """Lista do dono + pedidos de acesso que ele aprovou e ainda valem."""
    return tuple(dict.fromkeys((*owner_allowed_dirs(), *access_requests.granted_paths())))


@contextmanager
def _packet_submission(args: dict[str, Any]) -> Iterator[tuple[CreatorSubmission, SanitizerConfig]]:
    request_text = args.get("request")
    if not isinstance(request_text, str) or not request_text.strip():
        raise VerifyBridgeError("Campo 'request' e obrigatorio e deve conter o pedido inicial do usuario.")

    criteria_raw = args.get("criteria")
    if criteria_raw is not None and not isinstance(criteria_raw, list):
        raise VerifyBridgeError("Campo 'criteria' deve ser uma lista de strings.")

    ref_paths = _coerce_path_list(args.get("reference_files"), "reference_files")
    out_paths = _coerce_path_list(args.get("deliverable_files"), "deliverable_files")
    deliverable_text = args.get("deliverable_text")
    if deliverable_text is not None and not isinstance(deliverable_text, str):
        raise VerifyBridgeError("Campo 'deliverable_text' deve ser string.")

    base_dir_raw = args.get("base_dir")
    base_dir: Path | None = None
    if isinstance(base_dir_raw, str) and base_dir_raw.strip():
        base_dir = Path(base_dir_raw.strip()).expanduser().resolve()

    allow_structured = _arg_bool(args, "allow_structured")
    excerpts = _coerce_excerpts(args.get("code_excerpts"))
    markdown_text = _build_submission_markdown(request_text, criteria_raw)
    with tempfile.TemporaryDirectory(prefix="verify-bridge-mcp-") as tmp:
        # Alem das pastas do dono, so a temporaria onde gravamos `deliverable_text`.
        sanitizer_cfg = SanitizerConfig(
            allow_structured_outputs=allow_structured,
            allowed_dirs=(*_active_allowed_dirs(), Path(tmp).resolve()),
        )
        final_out_paths = list(out_paths)
        if deliverable_text and deliverable_text.strip():
            tmp_out = Path(tmp) / "entrega_texto.txt"
            tmp_out.write_text(deliverable_text.strip() + "\n", encoding="utf-8")
            final_out_paths.append(tmp_out)

        submission = CreatorSubmission(
            markdown_text=markdown_text,
            reference_files=tuple(ref_paths),
            deliverable_files=tuple(final_out_paths),
            base_dir=base_dir,
            code_excerpts=excerpts,
        )

        yield submission, sanitizer_cfg


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "verify_status",
        "description": (
            "Lista quais agentes verificadores estao prontos nesta maquina: "
            "assinaturas sem API (sub_claude, sub_antigravity, sub_codex) e chaves de API "
            "no ambiente (gemini, anthropic, openai). Chame antes de verificar quando nao souber "
            "qual verificador usar."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh": {
                    "type": "boolean",
                    "description": "Se true, ignora o cache de 30s e consulta novamente o status de login.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_delivery",
        "description": (
            "Envia a entrega atual para verificacao CEGA em outra IA (em conversa 100% nova e isolada) "
            "mantendo o agente Criador dentro da conversa viva com todo o contexto intacto. "
            "Remove justificativas/codigo, valida artefatos com rotulos neutros (REF-1, OUT-1), "
            "avalia pela rubrica deterministica e retorna se foi APROVADO ou o prompt objetivo de correcoes."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["request"],
            "properties": {
                "request": {
                    "type": "string",
                    "description": (
                        "Pedido inicial LITERAL do usuario (sem justificativas, explicacoes de "
                        "implementacao ou blocos de codigo do criador)."
                    ),
                },
                "deliverable_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Caminhos dos arquivos entregues para verificacao (imagens, texto, PDF, etc.).",
                },
                "deliverable_text": {
                    "type": "string",
                    "description": (
                        "Opcional: conteudo textual da entrega caso nao esteja salvo em arquivo "
                        "(sera gravado temporariamente como OUT-1.txt apenas para esta rodada)."
                    ),
                },
                "reference_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Caminhos dos arquivos de referencia enviados originalmente pelo usuario.",
                },
                "criteria": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Criterios explicitos de aceitacao informados pelo usuario (opcional).",
                },
                "verifier": {
                    "type": "string",
                    "description": (
                        "Verificador a usar: 'auto' (padrao), 'sub_claude', 'sub_antigravity', "
                        "'sub_codex', 'gemini', 'anthropic' ou 'openai'."
                    ),
                    "default": "auto",
                },
                "exclude_verifier": {
                    "type": "string",
                    "description": (
                        "Familia ou provedor do proprio Criador (ex.: 'claude', 'antigravity', 'codex') "
                        "para que o modo 'auto' escolha outra IA e evite auto-verificacao."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "Modelo especifico do verificador (opcional).",
                },
                "base_url": {
                    "type": "string",
                    "description": "URL customizada para provedores compativeis com OpenAI (ex.: Ollama/OpenRouter).",
                },
                "base_dir": {
                    "type": "string",
                    "description": (
                        "Pasta base para resolver caminhos relativos de reference_files e deliverable_files. "
                        "Nao amplia as pastas permitidas pelo dono (veja verify_status)."
                    ),
                },
                "allow_structured": {
                    "type": "boolean",
                    "description": "Permite artefatos estruturados (.html, .svg, .json, .xml) como entrega verificavel.",
                    "default": False,
                },
                "code_excerpts": {
                    "type": "array",
                    "maxItems": MAX_EXCERPTS,
                    "description": (
                        "Opcional: trechos curtos de codigo quando um criterio so pode ser conferido no codigo. "
                        f"Ate {MAX_EXCERPTS} trechos de ate {MAX_LINES_PER_EXCERPT} linhas, cada um ligado a um "
                        "criterio (E1 = primeiro item de 'criteria'). A ponte tira comentarios, docstrings e valores "
                        "que parecam segredo. Arquivo de codigo inteiro continua bloqueado."
                    ),
                    "items": {
                        "type": "object",
                        "required": ["path", "start_line", "end_line", "criterion"],
                        "properties": {
                            "path": {"type": "string", "description": "Arquivo de codigo dentro das pastas permitidas."},
                            "start_line": {"type": "integer", "minimum": 1},
                            "end_line": {"type": "integer", "minimum": 1},
                            "criterion": {"type": "string", "description": "Criterio ligado: 'E1', 'E2'..."},
                        },
                        "additionalProperties": False,
                    },
                },
                "session_id": {
                    "type": "string",
                    "description": "Identificador da tarefa para rastrear numero da rodada e estagnacao.",
                    "default": "default",
                },
                "reset_session": {
                    "type": "boolean",
                    "description": "Zera a contagem de rodadas desta session_id antes de verificar.",
                    "default": False,
                },
                "max_iterations": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "default": 5,
                    "description": "Limite recomendado de rodadas antes de sinalizar should_stop=true.",
                },
                "stagnation_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 2,
                    "description": "Numero de rodadas consecutivas com as mesmas falhas bloqueantes para sinalizar estagnacao.",
                },
                "include_acceptable": {
                    "type": "boolean",
                    "default": False,
                    "description": "Inclui observacoes aceitaveis (nao bloqueantes) no prompt de correcao.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_reset_session",
        "description": (
            "Limpa o contador de rodadas e estagnacao de uma session_id (ou de todas, se omitido) "
            "ao iniciar uma nova entrega dentro da mesma conversa."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "ID da sessao a resetar. Se omitido, limpa todas as sessoes.",
                },
            },
            "additionalProperties": False,
        },
    },
]


# Keep the preview tool's packet inputs aligned with the delivery tool's schema.
_delivery_schema = next(tool["inputSchema"] for tool in TOOLS_SCHEMA if tool["name"] == "verify_delivery")
TOOLS_SCHEMA.append({
    "name": "verify_prepare",
    "description": "Mostra o pacote cego local, arquivos aceitos ou bloqueados e criterios antes de verify_delivery. "
                   "Nao chama a IA verificadora nem consome uma rodada.",
    "inputSchema": {
        "type": "object",
        "required": _delivery_schema["required"],
        "properties": {
            key: _delivery_schema["properties"][key]
            for key in ("request", "deliverable_files", "deliverable_text", "reference_files",
                        "criteria", "base_dir", "allow_structured", "code_excerpts", "verifier")
        },
        "additionalProperties": False,
    },
})


TOOLS_SCHEMA.append({
    "name": "verify_request_access",
    "description": (
        "Pede ao dono da maquina acesso a uma pasta ou arquivo que a verificadora precisa ver. "
        "NAO libera nada sozinho: o pedido fica pendente ate o dono aprovar com um clique na tela do "
        "Verify Bridge (python3 -m verify_bridge ui, quadro 'Pedidos de acesso'). Aprovado, vale 2 horas. "
        "Use verify_status para ver se ja foi aprovado. Nunca edite a lista de pastas por conta propria."
    ),
    "inputSchema": {
        "type": "object",
        "required": ["paths", "reason"],
        "properties": {
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": access_requests.MAX_PATHS_PER_REQUEST,
                "description": "Pastas ou arquivos (o menor possivel). Disco inteiro e pasta pessoal sao recusados.",
            },
            "reason": {
                "type": "string",
                "description": "Uma frase para o dono: o que a verificadora precisa conferir ali. Nao vai para a verificadora.",
            },
            "base_dir": {"type": "string", "description": "Pasta base para caminhos relativos."},
        },
        "additionalProperties": False,
    },
})


class MCPServer:
    """Nucleo do servidor MCP do verify-bridge (testavel sem subprocesso)."""

    def __init__(
        self,
        *,
        verifier_factory: Callable[..., tuple[str, VerifierAgent]] | None = None,
        status_checker: Callable[..., list[dict[str, Any]]] | None = None,
    ) -> None:
        self._verifier_factory = verifier_factory
        self._status_checker = status_checker
        self.sessions = SessionTracker()
        self._initialized = False
        self._client_name = ""

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Processa uma mensagem JSON-RPC 2.0 e retorna a resposta (ou None para notificacoes)."""
        if not isinstance(message, dict):
            return _jsonrpc_error(None, -32600, "Requisicao JSON-RPC invalida.")

        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        # Notificacoes (sem 'id') nao recebem resposta JSON-RPC.
        is_notification = "id" not in message

        if not isinstance(method, str):
            return None if is_notification else _jsonrpc_error(req_id, -32600, "Campo 'method' ausente.")

        if method == "initialize":
            client_version = params.get("protocolVersion") if isinstance(params, dict) else None
            negotiated = (
                client_version
                if isinstance(client_version, str) and client_version in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            self._initialized = True
            client = params.get("clientInfo") if isinstance(params, dict) else None
            if isinstance(client, dict) and isinstance(client.get("name"), str):
                self._client_name = client["name"]
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                    "instructions": (
                        "Se faltar acesso a uma pasta, use verify_request_access e espere o dono aprovar. "
                        "Use verify_prepare para revisar o pacote localmente. Use verify_delivery para enviar entregas do usuario para verificacao cega "
                        "em outra IA mantendo o contexto vivo da conversa atual. Passe sempre o "
                        "pedido literal do usuario em 'request' e use 'exclude_verifier' com sua "
                        "propria familia de IA para garantir verificacao independente."
                    ),
                },
            )

        if method in ("notifications/initialized", "notifications/cancelled"):
            return None

        if method == "ping":
            return None if is_notification else _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": TOOLS_SCHEMA})

        if method == "tools/call":
            if not isinstance(params, dict):
                return _jsonrpc_error(req_id, -32602, "Parametros de tools/call devem ser um objeto.")
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str) or not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, -32602, "tools/call exige 'name' (str) e 'arguments' (object).")
            result = self._call_tool(tool_name, arguments)
            return _jsonrpc_result(req_id, result)

        if is_notification:
            return None
        return _jsonrpc_error(req_id, -32601, f"Metodo nao suportado: {method}")

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "verify_status":
                payload = self._tool_verify_status(arguments)
                return _tool_ok(payload, _format_status_summary(payload))
            if name == "verify_prepare":
                payload = self._tool_verify_prepare(arguments)
                return _tool_ok(payload, _format_prepare_summary(payload))
            if name == "verify_delivery":
                payload = self._tool_verify_delivery(arguments)
                return _tool_ok(payload, _format_delivery_summary(payload))
            if name == "verify_request_access":
                payload = self._tool_verify_request_access(arguments)
                return _tool_ok(payload, _format_access_summary(payload))
            if name == "verify_reset_session":
                payload = self._tool_verify_reset_session(arguments)
                return _tool_ok(payload, _format_reset_summary(payload))
            return _tool_error(f"Ferramenta desconhecida: {name}")
        except (VerifyBridgeError, ValueError, TypeError) as exc:
            return _tool_error(str(exc))
        except Exception as exc:  # noqa: BLE001
            return _tool_error(f"Erro interno no verify-bridge: {exc}")

    def _tool_verify_status(self, args: dict[str, Any]) -> dict[str, Any]:
        refresh = _arg_bool(args, "refresh")
        status = _available_verifiers(refresh=refresh, status_checker=self._status_checker)
        acesso = access_requests.snapshot()
        return {
            **status,
            "allowed_dirs": [str(p) for p in owner_allowed_dirs()],
            "granted_access": [
                {"id": g.get("id"), "paths": g.get("paths", []), "expires_at": g.get("expires_at")}
                for g in acesso["grants"]
            ],
            "pending_access_requests": [
                {"id": p.get("id"), "paths": p.get("paths", []), "expires_at": p.get("expires_at")}
                for p in acesso["pending"]
            ],
            "denied_access_requests": [{"id": d.get("id"), "paths": d.get("paths", [])} for d in acesso["decided"]],
        }

    def _tool_verify_request_access(self, args: dict[str, Any]) -> dict[str, Any]:
        paths = _coerce_path_list(args.get("paths"), "paths")
        if not paths:
            raise VerifyBridgeError("Informe ao menos uma pasta ou arquivo em 'paths'.")
        base_raw = args.get("base_dir")
        base = Path(base_raw.strip()).expanduser() if isinstance(base_raw, str) and base_raw.strip() else None
        if base is not None and not base.is_absolute():
            raise VerifyBridgeError("'base_dir' deve ser um caminho absoluto.")
        resolved = [
            (p.expanduser() if p.expanduser().is_absolute() else (base / p if base else p))
            for p in paths
        ]
        ja_liberadas = _active_allowed_dirs()
        if all(p.is_absolute() and _inside(p, ja_liberadas) for p in resolved):
            return {
                "status": "ja_permitido",
                "paths": [str(p) for p in resolved],
                "message": "Esses caminhos ja estao liberados. Pode verificar.",
            }
        request = access_requests.create_request(resolved, args.get("reason"), requester=self._client_name)
        return {
            "status": "pendente",
            "request_id": request["id"],
            "paths": request["paths"],
            "expires_at": request["expires_at"],
            "message": (
                "Pedido registrado. Avise o usuario: ele aprova com um clique na tela do Verify Bridge "
                "(python3 -m verify_bridge ui, quadro 'Pedidos de acesso'). Depois confira com verify_status."
            ),
        }

    def _tool_verify_reset_session(self, args: dict[str, Any]) -> dict[str, Any]:
        sid = args.get("session_id")
        if sid is not None and not isinstance(sid, str):
            raise VerifyBridgeError("'session_id' deve ser string.")
        cleared = self.sessions.reset(sid.strip() if isinstance(sid, str) and sid.strip() else None)
        return {"cleared_sessions": cleared}

    def _tool_verify_prepare(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_verifier = args.get("verifier", "auto")
        if not isinstance(raw_verifier, str):
            raise VerifyBridgeError("Campo 'verifier' deve ser string.")
        requested = raw_verifier.strip().lower() or "auto"
        verifier = None if requested == "auto" else VERIFIER_ALIASES.get(requested)
        if requested != "auto" and verifier is None:
            raise VerifyBridgeError(f"Verificador desconhecido: {requested}.")

        with _packet_submission(args) as (submission, config):
            packet, audit = collect_and_sanitize(submission, config=config)

        problems = []
        if not packet.deliverables:
            problems.append("Nenhuma entrega valida para verificar.")
        if audit.rejected_files:
            problems.append("Corrija os arquivos bloqueados ou ausentes antes de enviar.")

        notes = list(audit.warnings)
        if any(artifact.kind is ArtifactKind.DOCUMENT for artifact in packet.artifacts):
            if verifier == "openai":
                problems.append("O conector compativel com OpenAI nao envia PDF.")
            elif verifier is None:
                notes.append("O modo auto ainda nao selecionou um conector. Para PDF por API, use Anthropic ou Gemini.")

        return {
            "ready": not problems,
            "request": packet.original_prompt,
            "criteria": [
                {"id": f"E{number}", "requirement": requirement}
                for number, requirement in enumerate(packet.acceptance_criteria, start=1)
            ],
            "artifacts": [
                {"label": a.label, "role": a.role.value, "kind": a.kind.value, "metadata": a.metadata_line}
                for a in packet.artifacts
            ],
            "rejected_files": [item.to_dict() for item in audit.rejected_files],
            "problems": problems,
            "notes": notes,
            "verifier": verifier,
        }

    def _tool_verify_delivery(self, args: dict[str, Any]) -> dict[str, Any]:
        include_acceptable = _arg_bool(args, "include_acceptable")
        session_id = str(args.get("session_id") or "default").strip() or "default"
        reset_session = _arg_bool(args, "reset_session")

        max_iterations = _arg_int(args, "max_iterations", 5, 20)
        stagnation_limit = _arg_int(args, "stagnation_limit", 2, 10)

        verifier_name = args.get("verifier", "auto")
        exclude_verifier = args.get("exclude_verifier")
        model = str(args.get("model") or "")
        base_url = str(args.get("base_url") or "")

        with _packet_submission(args) as (submission, sanitizer_cfg):
            if self._verifier_factory is not None:
                verifier_used, verifier = self._verifier_factory(
                    verifier_name,
                    model=model,
                    base_url=base_url,
                    exclude_verifier=exclude_verifier,
                )
            else:
                verifier_used, verifier = resolve_verifier(
                    verifier_name,
                    model=model,
                    base_url=base_url,
                    exclude_verifier=exclude_verifier,
                    status_checker=self._status_checker,
                )

            iteration_num = self.sessions.next_iteration(session_id, reset=reset_session)
            # Aprovar so uma parte do que foi pedido seria um falso "aprovado".
            packet, sanitization, report, correction = verify_once(
                submission,
                verifier,
                sanitizer_config=sanitizer_cfg,
                iteration=iteration_num,
                include_acceptable_in_prompt=include_acceptable,
            )

        session_info = self.sessions.record(
            session_id,
            approved=report.approved,
            blocking_signature=report.blocking_signature(),
            max_iterations=max_iterations,
            stagnation_limit=stagnation_limit,
        )

        same_family_warning = False
        excluded_family = _normalize_family(exclude_verifier)
        if excluded_family is not None and PROVIDER_FAMILY.get(verifier_used) == excluded_family:
            same_family_warning = True

        return {
            "approved": report.approved,
            "status": report.status.value,
            "verifier_used": verifier_used,
            "same_family_warning": same_family_warning,
            "session_id": session_id,
            "iteration": session_info["iteration"],
            "max_iterations": max_iterations,
            "stagnated": session_info["stagnated"],
            "should_stop": session_info["should_stop"],
            "stop_reason": session_info["stop_reason"],
            "counts": report.counts,
            "sent_request": packet.original_prompt,
            "sent_criteria": list(packet.acceptance_criteria),
            "sent_artifacts": [a.metadata_line for a in packet.artifacts],
            "sanitization": sanitization.to_dict(),
            "correction_prompt": correction.prompt_text,
            "report": report.to_dict(),
        }


def _inside(path: Path, bases: tuple[Path, ...]) -> bool:
    try:
        real = path.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False
    return any(real.is_relative_to(base) for base in bases)


def _format_access_summary(payload: dict[str, Any]) -> str:
    lines = ["ACESSO JA LIBERADO" if payload["status"] == "ja_permitido" else "PEDIDO DE ACESSO PENDENTE (o dono precisa aprovar)"]
    if payload.get("request_id"):
        lines.append(f"- Pedido: {payload['request_id']}")
    lines.extend(f"- {p}" for p in payload["paths"])
    lines.append(payload["message"])
    return "\n".join(lines)


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_ok(payload: dict[str, Any], summary_text: str) -> dict[str, Any]:
    return {
        "content": [
            {"type": "text", "text": summary_text},
        ],
        "structuredContent": payload,
        "isError": False,
    }


def _tool_error(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": f"ERRO: {message}"}],
        "isError": True,
    }


def _format_prepare_summary(payload: dict[str, Any]) -> str:
    lines = ["PACOTE PRONTO PARA ENVIO" if payload["ready"] else "PACOTE PRECISA DE AJUSTES"]
    lines.extend(f"- {item}" for item in payload["problems"])
    lines.extend(f"- {item['path']}: {item['reason']}" for item in payload["rejected_files"])
    lines.extend(f"- {item['id']}: {item['requirement']}" for item in payload["criteria"])
    lines.extend(f"- {item['metadata']}" for item in payload["artifacts"])
    lines.extend(f"- {item}" for item in payload["notes"])
    return "\n".join(lines)


def _format_status_summary(payload: dict[str, Any]) -> str:
    lines = ["VERIFICADORES DISPONIVEIS:"]
    ready = payload.get("ready_verifiers", [])
    lines.append(f"- Prontos agora: {', '.join(ready) if ready else '(nenhum)'}")
    lines.append("")
    lines.append("Assinaturas (sem chave de API):")
    for item in payload.get("subscriptions", []):
        flag = "PRONTO" if (item.get("installed") and item.get("logged_in")) else "indisponivel"
        lines.append(f"- sub_{item['id']} ({item['label']}): {flag} — {item.get('detail', '')}")
    lines.append("")
    pastas = payload.get("allowed_dirs") or []
    lines.append("Pastas permitidas para envio de arquivos (definidas pelo dono):")
    lines.extend(f"- {pasta}" for pasta in pastas)
    if not pastas:
        lines.append("- (nenhuma: so deliverable_text funciona; o dono define com install --allow-dir PASTA)")
    for grant in payload.get("granted_access") or []:
        lines.append(f"- liberado pelo dono (pedido {grant['id']}, por tempo limitado): {', '.join(grant['paths'])}")
    for pending in payload.get("pending_access_requests") or []:
        lines.append(f"- aguardando o dono aprovar (pedido {pending['id']}): {', '.join(pending['paths'])}")
    for denied in payload.get("denied_access_requests") or []:
        lines.append(f"- recusado pelo dono (pedido {denied['id']}): {', '.join(denied['paths'])}")
    lines.append("")
    lines.append("APIs no ambiente:")
    for name, ok in payload.get("env_apis", {}).items():
        lines.append(f"- {name}: {'configurada' if ok else 'sem chave'}")
    return "\n".join(lines)


def _format_reset_summary(payload: dict[str, Any]) -> str:
    cleared = payload.get("cleared_sessions", [])
    if not cleared:
        return "Nenhuma sessao ativa para limpar."
    return f"Sessoes limpas: {', '.join(cleared)}"


def _format_delivery_summary(payload: dict[str, Any]) -> str:
    counts = payload["counts"]
    header = (
        f"STATUS: {payload['status'].upper()} | "
        f"Verificador: {payload['verifier_used']} | "
        f"Rodada: {payload['iteration']}/{payload['max_iterations']} | "
        f"Falhas: critico={counts['critico']}, moderado={counts['moderado']}, aceitavel={counts['aceitavel']}"
    )
    lines = [header]
    if payload.get("same_family_warning"):
        lines.append(
            "AVISO: Nao havia outro verificador de familia diferente logado; "
            "a verificacao rodou em conversa cega, mas na mesma familia do Criador."
        )
    if payload.get("stagnated"):
        lines.append(
            "PARADA RECOMENDADA (ESTAGNADO): As mesmas falhas bloqueantes se repetiram. "
            "Interrompa o loop automatico e reporte a situacao ao usuario."
        )
    elif payload.get("should_stop") and not payload.get("approved"):
        lines.append(
            f"PARADA RECOMENDADA ({payload.get('stop_reason')}): Limite de rodadas atingido. "
            "Reporte o estado atual ao usuario."
        )

    lines.append("")
    lines.append("PEDIDO ENVIADO AO VERIFICADOR CEGO:")
    lines.append(payload["sent_request"])

    if payload["sent_artifacts"]:
        lines.append("")
        lines.append("ARTEFATOS VERIFICADOS:")
        for item in payload["sent_artifacts"]:
            lines.append(f"- {item}")

    rejected = payload["sanitization"].get("rejected_files", [])
    if rejected:
        lines.append("")
        lines.append("ARQUIVOS BLOQUEADOS PELO FILTRO CEGO:")
        for rf in rejected:
            lines.append(f"- {rf['path']} ({rf['role']}): {rf['reason']}")

    lines.append("")
    lines.append(payload["correction_prompt"].strip())
    return "\n".join(lines)


def _read_mcp_message(stream: BinaryIO) -> tuple[dict[str, Any] | None, str]:
    """Le uma mensagem JSON-RPC do stream (auto-detecta Content-Length vs NDJSON)."""
    while True:
        first_line = stream.readline(MAX_MESSAGE_BYTES + 1)
        if not first_line:
            return None, "ndjson"
        if len(first_line) > MAX_MESSAGE_BYTES:
            while first_line and not first_line.endswith(b"\n"):
                first_line = stream.readline(MAX_MESSAGE_BYTES)
            raise ValueError("Mensagem acima do limite permitido.")
        stripped = first_line.strip()
        if not stripped:
            continue

        # Framing estilo LSP/MCP: Content-Length: N\r\n\r\n<body>
        lower = stripped.lower()
        if lower.startswith(b"content-length:"):
            try:
                content_length = int(stripped.split(b":", 1)[1].strip())
            except ValueError as exc:
                raise ValueError(f"Header Content-Length invalido: {stripped!r}") from exc
            if not 0 < content_length <= MAX_MESSAGE_BYTES:
                raise ValueError("Content-Length fora do limite permitido.")
            # Consome headers restantes ate a linha em branco.
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(content_length)
            if not body:
                return None, "content-length"
            return json.loads(body.decode("utf-8")), "content-length"

        # Framing NDJSON (padrao MCP 2025-03-26 / stdio): uma linha JSON.
        return json.loads(stripped.decode("utf-8")), "ndjson"


def _write_mcp_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header)
        stream.write(encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    server: MCPServer | None = None,
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Executa o loop principal do servidor MCP sobre stdin/stdout binarios."""
    srv = server or MCPServer()
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer

    while True:
        try:
            msg, framing = _read_mcp_message(in_stream)
        except json.JSONDecodeError as exc:
            _write_mcp_message(out_stream, _jsonrpc_error(None, -32700, f"JSON invalido: {exc}"), "ndjson")
            continue
        except ValueError as exc:
            _write_mcp_message(out_stream, _jsonrpc_error(None, -32600, str(exc)), "ndjson")
            continue
        except RecursionError:
            _write_mcp_message(out_stream, _jsonrpc_error(None, -32700, "JSON aninhado demais."), "ndjson")
            continue

        if msg is None:
            break

        response = srv.handle_message(msg)
        if response is not None:
            _write_mcp_message(out_stream, response, framing)

    return 0
