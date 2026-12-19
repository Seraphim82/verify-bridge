"""Pedidos de acesso a pastas, aprovados pelo dono com um clique na tela.

A IA orquestradora (pelo MCP) so PEDE: o pedido fica pendente. Quem libera e o
dono, na tela local protegida por senha. A liberacao vale por tempo limitado e
so soma pastas; nunca muda a lista do dono (`install --allow-dir`).

Os pedidos ficam num arquivo JSON na pasta de dados do Verify Bridge
(`~/.verify-bridge`, ou `VERIFY_BRIDGE_HOME`). Um programa rodando como o seu
usuario pode editar esse arquivo, assim como pode editar a configuracao do MCP:
e a mesma pendencia ja registrada em docs/STATUS.md.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from .allowed_dirs import is_too_broad
from .models import VerifyBridgeError
from .sanitizer import is_sensitive_path

HOME_ENV = "VERIFY_BRIDGE_HOME"
STORE_NAME = "pedidos-de-acesso.json"
GRANT_SECONDS = 2 * 60 * 60  # liberacao vale 2 horas
PENDING_SECONDS = 30 * 60  # pedido sem resposta expira em 30 minutos
DECIDED_KEEP_SECONDS = 60 * 60  # recusas ficam visiveis por 1 hora
MAX_PATHS_PER_REQUEST = 5
MAX_PENDING = 20
MAX_REASON_CHARS = 300
_LOCK_WAIT_SECONDS = 3.0
_LOCK_STALE_SECONDS = 15.0


def data_dir() -> Path:
    custom = os.environ.get(HOME_ENV, "").strip()
    return Path(custom).expanduser() if custom else Path.home() / ".verify-bridge"


def store_path() -> Path:
    return data_dir() / STORE_NAME


def _empty() -> dict[str, list[dict[str, Any]]]:
    return {"pending": [], "grants": [], "decided": []}


def _load() -> dict[str, list[dict[str, Any]]]:
    try:
        raw = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    data = _empty()
    for key in data:
        items = raw.get(key)
        if isinstance(items, list):
            data[key] = [item for item in items if isinstance(item, dict)]
    return data


def _save(data: dict[str, list[dict[str, Any]]]) -> None:
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = store_path()
    tmp = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    os.replace(tmp, target)


class _Lock:
    """Trava simples por arquivo (MCP e tela sao processos diferentes)."""

    def __enter__(self) -> "_Lock":
        folder = data_dir()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = folder / f"{STORE_NAME}.lock"
        deadline = time.monotonic() + _LOCK_WAIT_SECONDS
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > _LOCK_STALE_SECONDS:
                        self.path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise VerifyBridgeError("Pedidos de acesso ocupados. Tente de novo em instantes.")
                time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def _prune(data: dict[str, list[dict[str, Any]]], now: float) -> None:
    def alive(item: dict[str, Any], key: str) -> bool:
        value = item.get(key)
        return isinstance(value, (int, float)) and value > now

    data["pending"] = [p for p in data["pending"] if alive(p, "expires_at")]
    data["grants"] = [g for g in data["grants"] if alive(g, "expires_at")]
    data["decided"] = [d for d in data["decided"] if alive(d, "keep_until")]


def _check_path(path: Path) -> str | None:
    """Motivo para recusar a pasta, ou None se ela pode ser liberada."""
    try:
        if not path.is_absolute():
            return "caminho precisa ser absoluto"
        real = path.resolve(strict=True)
    except FileNotFoundError:
        return "nao encontrado"
    except (OSError, RuntimeError, ValueError):
        return "caminho invalido"
    if not (real.is_dir() or real.is_file()):
        return "nao e pasta nem arquivo"
    if is_too_broad(real):
        return "ampla demais (disco inteiro ou pasta pessoal)"
    if is_sensitive_path(path, real):
        return "pasta ou arquivo sensivel"
    return None


def _clean_reason(reason: Any) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise VerifyBridgeError("Campo 'reason' e obrigatorio: diga em uma frase por que a verificadora precisa ver isso.")
    text = " ".join("".join(ch for ch in reason if ch.isprintable()).split())
    return text[:MAX_REASON_CHARS]


def create_request(paths: list[Path], reason: Any, *, requester: str = "", now: float | None = None) -> dict[str, Any]:
    """Registra um pedido pendente. Nao libera nada sozinho."""
    now = time.time() if now is None else now
    if not paths:
        raise VerifyBridgeError("Informe ao menos uma pasta ou arquivo em 'paths'.")
    if len(paths) > MAX_PATHS_PER_REQUEST:
        raise VerifyBridgeError(f"No maximo {MAX_PATHS_PER_REQUEST} caminhos por pedido.")
    clean_reason = _clean_reason(reason)
    resolved: list[str] = []
    for path in paths:
        motivo = _check_path(path)
        if motivo:
            raise VerifyBridgeError(f"Nao da para pedir acesso a {path}: {motivo}.")
        resolved.append(str(path.resolve()))
    resolved = list(dict.fromkeys(resolved))

    with _Lock():
        data = _load()
        _prune(data, now)
        if len(data["pending"]) >= MAX_PENDING:
            raise VerifyBridgeError("Ja existem pedidos demais aguardando o dono. Espere ele responder.")
        request = {
            "id": secrets.token_hex(6),
            "paths": resolved,
            "reason": clean_reason,
            "requester": " ".join(str(requester).split())[:60],
            "created_at": now,
            "expires_at": now + PENDING_SECONDS,
        }
        data["pending"].append(request)
        _save(data)
    return {**request, "status": "pendente"}


def decide(request_id: str, approve: bool, *, now: float | None = None) -> dict[str, Any]:
    """Aprova ou recusa um pedido. So a tela local (com senha) chama isto."""
    now = time.time() if now is None else now
    with _Lock():
        data = _load()
        _prune(data, now)
        request = next((p for p in data["pending"] if p.get("id") == request_id), None)
        if request is None:
            raise VerifyBridgeError("Pedido nao encontrado ou ja expirou.")
        data["pending"] = [p for p in data["pending"] if p is not request]
        paths = [str(p) for p in request.get("paths", []) if isinstance(p, str)]
        if approve:
            # Confere de novo: a pasta pode ter mudado desde o pedido.
            for raw in paths:
                motivo = _check_path(Path(raw))
                if motivo:
                    _save(data)
                    raise VerifyBridgeError(f"Pedido descartado: {raw} {motivo}.")
            grant = {
                "id": request_id,
                "paths": paths,
                "reason": request.get("reason", ""),
                "approved_at": now,
                "expires_at": now + GRANT_SECONDS,
            }
            data["grants"].append(grant)
            result = {**grant, "status": "aprovado"}
        else:
            data["decided"].append(
                {"id": request_id, "paths": paths, "status": "recusado", "keep_until": now + DECIDED_KEEP_SECONDS}
            )
            result = {"id": request_id, "paths": paths, "status": "recusado"}
        _save(data)
    return result


def revoke(grant_id: str, *, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with _Lock():
        data = _load()
        _prune(data, now)
        before = len(data["grants"])
        data["grants"] = [g for g in data["grants"] if g.get("id") != grant_id]
        changed = len(data["grants"]) != before
        _save(data)
    return changed


def snapshot(*, now: float | None = None) -> dict[str, list[dict[str, Any]]]:
    """Pedidos pendentes, liberacoes ativas e recusas recentes (so leitura)."""
    now = time.time() if now is None else now
    data = _load()
    _prune(data, now)
    return data


def granted_paths(*, now: float | None = None) -> tuple[Path, ...]:
    """Pastas liberadas e ainda validas, conferidas de novo na hora do uso."""
    out: list[Path] = []
    for grant in snapshot(now=now)["grants"]:
        for raw in grant.get("paths", []):
            if isinstance(raw, str) and _check_path(Path(raw)) is None:
                out.append(Path(raw).resolve())
    return tuple(dict.fromkeys(out))
