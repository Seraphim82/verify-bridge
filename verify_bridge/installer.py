"""Instalador automatico do servidor MCP + Skill do verify-bridge.

Registra o servidor MCP (`python3 -m verify_bridge mcp`) e instala a skill
`verify-bridge` (padrao Agent Skills) nos agentes de codigo presentes na maquina:

- Antigravity : ~/.gemini/config/mcp_config.json + ~/.gemini/config/skills/verify-bridge/SKILL.md
- Claude Code : ~/.claude.json                   + ~/.claude/skills/verify-bridge/SKILL.md
- Codex CLI   : ~/.codex/config.toml             + ~/.codex/skills/verify-bridge/SKILL.md
- Cursor      : ~/.cursor/mcp.json               + ~/.cursor/skills/verify-bridge/SKILL.md

Sempre preserva configuracoes pre-existentes e permite `--dry-run` e `--uninstall`.
Zero dependencias externas.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .allowed_dirs import ALLOWED_DIRS_ENV, is_too_broad
from .models import VerifyBridgeError

SERVER_KEY = "verify-bridge"
SKILL_DIR_NAME = "verify-bridge"
ALL_TARGETS = ("antigravity", "claude", "codex", "cursor")

TOML_BEGIN = "# BEGIN verify-bridge MCP"
TOML_END = "# END verify-bridge MCP"
BACKUP_SUFFIX = ".verify-bridge.bak"


@dataclass(frozen=True)
class TargetSpec:
    id: str
    label: str
    binary: str
    mcp_format: str  # "json" | "toml"
    mcp_rel_path: tuple[str, ...]
    skill_rel_path: tuple[str, ...]
    detect_rel_dirs: tuple[tuple[str, ...], ...]


TARGET_SPECS: dict[str, TargetSpec] = {
    "antigravity": TargetSpec(
        id="antigravity",
        label="Antigravity",
        binary="agy",
        mcp_format="json",
        mcp_rel_path=(".gemini", "config", "mcp_config.json"),
        skill_rel_path=(".gemini", "config", "skills", SKILL_DIR_NAME, "SKILL.md"),
        detect_rel_dirs=((".gemini", "config"), (".gemini", "antigravity")),
    ),
    "claude": TargetSpec(
        id="claude",
        label="Claude Code",
        binary="claude",
        mcp_format="json",
        mcp_rel_path=(".claude.json",),
        skill_rel_path=(".claude", "skills", SKILL_DIR_NAME, "SKILL.md"),
        detect_rel_dirs=((".claude",), (".claude.json",)),
    ),
    "codex": TargetSpec(
        id="codex",
        label="Codex CLI",
        binary="codex",
        mcp_format="toml",
        mcp_rel_path=(".codex", "config.toml"),
        skill_rel_path=(".codex", "skills", SKILL_DIR_NAME, "SKILL.md"),
        detect_rel_dirs=((".codex",),),
    ),
    "cursor": TargetSpec(
        id="cursor",
        label="Cursor",
        binary="cursor",
        mcp_format="json",
        mcp_rel_path=(".cursor", "mcp.json"),
        skill_rel_path=(".cursor", "skills", SKILL_DIR_NAME, "SKILL.md"),
        detect_rel_dirs=((".cursor",),),
    ),
}


@dataclass(frozen=True)
class TargetActionResult:
    target: str
    label: str
    action: str  # "install" | "uninstall"
    dry_run: bool
    mcp_path: Path
    skill_path: Path
    mcp_changed: bool
    skill_changed: bool
    note: str = ""
    allowed_dirs: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "label": self.label,
            "action": self.action,
            "dry_run": self.dry_run,
            "mcp_path": str(self.mcp_path),
            "skill_path": str(self.skill_path),
            "mcp_changed": self.mcp_changed,
            "skill_changed": self.skill_changed,
            "note": self.note,
            "allowed_dirs": self.allowed_dirs,
        }


def default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def find_skill_source(repo_root: Path | None = None) -> Path:
    root = (repo_root or default_repo_root()).resolve()
    candidate = root / "skills" / SKILL_DIR_NAME / "SKILL.md"
    if candidate.is_file():
        return candidate
    # Instalado via pip nao existe a pasta skills/: vale a copia dentro do pacote.
    embutida = Path(__file__).resolve().parent / "skill" / "SKILL.md"
    if embutida.is_file():
        return embutida
    raise VerifyBridgeError(f"Arquivo da skill nao encontrado em: {candidate}")


def detect_targets(
    *,
    home_dir: Path | None = None,
    which_fn: Any = shutil.which,
) -> list[str]:
    """Retorna os alvos detectados nesta maquina (pasta existente ou binario no PATH)."""
    home = (home_dir or Path.home()).resolve()
    found: list[str] = []
    for target_id in ALL_TARGETS:
        spec = TARGET_SPECS[target_id]
        has_dir = any((home.joinpath(*parts)).exists() for parts in spec.detect_rel_dirs)
        has_bin = bool(which_fn(spec.binary)) if which_fn else False
        if has_dir or has_bin:
            found.append(target_id)
    return found


def build_mcp_server_entry(
    *,
    python_executable: str | None = None,
    repo_root: Path | None = None,
    allowed_dirs: str = "",
) -> dict[str, Any]:
    py = python_executable or sys.executable
    root = (repo_root or default_repo_root()).resolve()
    env = {"PYTHONPATH": str(root)}
    if allowed_dirs:
        env[ALLOWED_DIRS_ENV] = allowed_dirs
    return {
        "command": str(py),
        "args": ["-m", "verify_bridge", "mcp"],
        "env": env,
    }


def _normalize_allowed_dirs(folders: list[str] | tuple[str, ...]) -> str:
    """Valida as pastas pedidas pelo dono antes de gravar qualquer configuracao."""
    result: list[str] = []
    for item in folders:
        if not item.strip() or os.pathsep in item:
            raise VerifyBridgeError(f"Pasta invalida em --allow-dir: '{item}'.")
        path = Path(item.strip()).expanduser().resolve()
        if is_too_broad(path):
            raise VerifyBridgeError(
                f"Pasta ampla demais: {path}. Escolha pastas especificas, nunca o disco "
                "ou a pasta pessoal inteira."
            )
        if path.is_file():
            raise VerifyBridgeError(f"--allow-dir precisa ser uma pasta, nao um arquivo: {path}")
        if str(path) not in result:
            result.append(str(path))
    return os.pathsep.join(result)


def _current_allowed_dirs(mcp_path: Path, mcp_format: str) -> str:
    """Lista ja gravada neste agente, para reinstalar sem perder a escolha do dono."""
    if not mcp_path.is_file():
        return ""
    text = mcp_path.read_text(encoding="utf-8")
    try:
        if mcp_format == "json":
            value = json.loads(text)["mcpServers"][SERVER_KEY]["env"][ALLOWED_DIRS_ENV]
        else:
            table = re.search(
                rf"^\[mcp_servers\.{re.escape(SERVER_KEY)}\.env\][^\n]*\n((?:(?!\[)[^\n]*\n?)*)", text, re.M
            )
            line = re.search(rf'^{ALLOWED_DIRS_ENV}\s*=\s*("(?:[^"\\]|\\.)*")', table.group(1), re.M)
            value = json.loads(line.group(1))
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""  # arquivo invalido e tratado na hora de gravar
    return value if isinstance(value, str) else ""


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _render_codex_toml_block(entry: dict[str, Any]) -> str:
    args_str = ", ".join(_toml_quote(str(a)) for a in entry["args"])
    env_lines = [f"{key} = {_toml_quote(str(value))}" for key, value in entry["env"].items()]
    return "\n".join(
        [
            TOML_BEGIN,
            f"[mcp_servers.{SERVER_KEY}]",
            f"command = {_toml_quote(str(entry['command']))}",
            f"args = [{args_str}]",
            "",
            f"[mcp_servers.{SERVER_KEY}.env]",
            *env_lines,
            TOML_END,
        ]
    )


def _strip_codex_toml_block(text: str) -> tuple[str, bool]:
    """Remove o bloco gerenciado do verify-bridge de um config.toml do Codex."""
    pattern = re.compile(
        rf"\n?{re.escape(TOML_BEGIN)}.*?{re.escape(TOML_END)}\n?",
        re.DOTALL,
    )
    if pattern.search(text):
        cleaned = pattern.sub("\n", text).strip()
        return (cleaned + "\n" if cleaned else ""), True

    # Fallback: se o usuario editou manualmente sem os marcadores, remove secoes exatas.
    lines = text.splitlines()
    out: list[str] = []
    skipping = False
    removed = False
    # Reconhece [tabela] e [[tabela em lista]], com comentario opcional.
    section_re = re.compile(r"^\s*\[\[?([^\[\]]+)\]\]?\s*(?:#.*)?$")
    for line in lines:
        m = section_re.match(line)
        if m:
            sec = m.group(1).strip()
            if sec in (f"mcp_servers.{SERVER_KEY}", f"mcp_servers.{SERVER_KEY}.env"):
                skipping = True
                removed = True
                continue
            skipping = False
        if not skipping:
            out.append(line)
    if not removed:
        return text, False
    cleaned = "\n".join(out).strip()
    return (cleaned + "\n" if cleaned else ""), True


def _write_config(path: Path, content: str, *, backup: bool = True) -> None:
    """Grava com copia de seguranca e troca atomica (nunca deixa arquivo pela metade).

    A copia e feita so na primeira alteracao: ela guarda o arquivo como era antes
    do Verify-Bridge e nao e sobrescrita por reinstalacoes.

    Segue links simbolicos (dotfiles) e preserva a permissao do original, porque
    essas configuracoes podem conter tokens.
    """
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    mode: int | None = None
    if target.is_file():
        mode = stat.S_IMODE(target.stat().st_mode)
        copia = path.with_name(path.name + BACKUP_SUFFIX)
        if backup and not copia.exists():
            shutil.copy2(target, copia)

    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".verify-bridge-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp.chmod(mode if mode is not None else 0o600)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def _upsert_json_mcp(
    mcp_path: Path,
    entry: dict[str, Any],
    *,
    dry_run: bool,
) -> bool:
    data: dict[str, Any]
    if mcp_path.exists():
        raw = mcp_path.read_text(encoding="utf-8").strip()
        if raw:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise VerifyBridgeError(
                    f"Arquivo JSON invalido em {mcp_path}; corrija manualmente antes de instalar: {exc}"
                ) from exc
            if not isinstance(parsed, dict):
                raise VerifyBridgeError(f"Esperado objeto JSON raiz em {mcp_path}.")
            data = parsed
        else:
            data = {}
    else:
        data = {}

    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise VerifyBridgeError(f"Campo 'mcpServers' em {mcp_path} nao e um objeto JSON.")

    if servers.get(SERVER_KEY) == entry:
        return False

    servers[SERVER_KEY] = entry
    if not dry_run:
        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        _write_config(mcp_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True


def _remove_json_mcp(mcp_path: Path, *, dry_run: bool) -> bool:
    if not mcp_path.is_file():
        return False
    raw = mcp_path.read_text(encoding="utf-8").strip()
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VerifyBridgeError(f"Arquivo JSON invalido em {mcp_path}: {exc}") from exc
    if not isinstance(data, dict):
        return False
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or SERVER_KEY not in servers:
        return False

    del servers[SERVER_KEY]
    if not dry_run:
        _write_config(mcp_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True


def _upsert_toml_mcp(
    mcp_path: Path,
    entry: dict[str, Any],
    *,
    dry_run: bool,
) -> bool:
    existing = mcp_path.read_text(encoding="utf-8") if mcp_path.is_file() else ""
    base, _ = _strip_codex_toml_block(existing)
    block = _render_codex_toml_block(entry)
    new_content = (base.rstrip() + "\n\n" + block + "\n") if base.strip() else (block + "\n")
    if new_content == existing:
        return False
    if not dry_run:
        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        _write_config(mcp_path, new_content)
    return True


def _remove_toml_mcp(mcp_path: Path, *, dry_run: bool) -> bool:
    if not mcp_path.is_file():
        return False
    existing = mcp_path.read_text(encoding="utf-8")
    cleaned, changed = _strip_codex_toml_block(existing)
    if not changed:
        return False
    if not dry_run:
        _write_config(mcp_path, cleaned)
    return True


def _install_skill(skill_src: Path, skill_dest: Path, *, dry_run: bool) -> bool:
    content = skill_src.read_text(encoding="utf-8")
    if skill_dest.is_file() and skill_dest.read_text(encoding="utf-8") == content:
        return False
    if not dry_run:
        skill_dest.parent.mkdir(parents=True, exist_ok=True)
        # A skill e nossa: sem copia, para a pasta poder sumir na desinstalacao.
        _write_config(skill_dest, content, backup=False)
    return True


def _remove_skill(skill_dest: Path, *, dry_run: bool) -> bool:
    skill_dir = skill_dest.parent
    if not skill_dest.exists() and not skill_dir.exists():
        return False
    if not dry_run:
        # Inclui a copia que versoes anteriores deixavam ao lado da skill.
        for item in (skill_dest, skill_dest.with_name(skill_dest.name + BACKUP_SUFFIX)):
            if item.is_file():
                item.unlink()
        if skill_dir.is_dir():
            try:
                skill_dir.rmdir()
            except OSError:
                pass
    return True


def install_targets(
    targets: list[str] | tuple[str, ...] | str = "auto",
    *,
    home_dir: Path | None = None,
    repo_root: Path | None = None,
    python_executable: str | None = None,
    dry_run: bool = False,
    uninstall: bool = False,
    which_fn: Any = shutil.which,
    allowed_dirs: list[str] | tuple[str, ...] | None = None,
) -> list[TargetActionResult]:
    """Instala ou remove o MCP + Skill nos agentes escolhidos."""
    home = (home_dir or Path.home()).resolve()
    root = (repo_root or default_repo_root()).resolve()

    if isinstance(targets, str):
        requested = [targets]
    else:
        requested = list(targets)

    resolved_ids: list[str] = []
    for item in requested:
        key = item.strip().lower()
        if key == "auto":
            for detected in detect_targets(home_dir=home, which_fn=which_fn):
                if detected not in resolved_ids:
                    resolved_ids.append(detected)
        elif key == "all":
            for tid in ALL_TARGETS:
                if tid not in resolved_ids:
                    resolved_ids.append(tid)
        elif key in TARGET_SPECS:
            if key not in resolved_ids:
                resolved_ids.append(key)
        else:
            valid = ", ".join(("auto", "all", *ALL_TARGETS))
            raise VerifyBridgeError(f"Alvo desconhecido: '{item}'. Opcoes: {valid}.")

    if not resolved_ids:
        return []

    requested_dirs = _normalize_allowed_dirs(allowed_dirs) if allowed_dirs else None
    skill_src = None if uninstall else find_skill_source(root)

    results: list[TargetActionResult] = []
    for tid in resolved_ids:
        spec = TARGET_SPECS[tid]
        mcp_path = home.joinpath(*spec.mcp_rel_path)
        skill_path = home.joinpath(*spec.skill_rel_path)
        dirs = ""
        if not uninstall:
            dirs = requested_dirs or _current_allowed_dirs(mcp_path, spec.mcp_format)
        entry = build_mcp_server_entry(
            python_executable=python_executable, repo_root=root, allowed_dirs=dirs
        )

        if uninstall:
            mcp_changed = (
                _remove_json_mcp(mcp_path, dry_run=dry_run)
                if spec.mcp_format == "json"
                else _remove_toml_mcp(mcp_path, dry_run=dry_run)
            )
            skill_changed = _remove_skill(skill_path, dry_run=dry_run)
            action = "uninstall"
        else:
            assert skill_src is not None
            mcp_changed = (
                _upsert_json_mcp(mcp_path, entry, dry_run=dry_run)
                if spec.mcp_format == "json"
                else _upsert_toml_mcp(mcp_path, entry, dry_run=dry_run)
            )
            skill_changed = _install_skill(skill_src, skill_path, dry_run=dry_run)
            action = "install"

        results.append(
            TargetActionResult(
                target=tid,
                label=spec.label,
                action=action,
                dry_run=dry_run,
                mcp_path=mcp_path,
                skill_path=skill_path,
                mcp_changed=mcp_changed,
                skill_changed=skill_changed,
                allowed_dirs=dirs,
            )
        )
    return results
