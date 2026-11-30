"""Pastas de onde o MCP pode enviar arquivos a outra IA.

Quem define a lista e o dono da maquina (`install --allow-dir`), na variavel de
ambiente do servidor MCP. Nenhum argumento da chamada do agente a amplia.
"""

from __future__ import annotations

import os
from pathlib import Path

ALLOWED_DIRS_ENV = "VERIFY_BRIDGE_ALLOWED_DIRS"


def is_too_broad(path: Path) -> bool:
    """O disco inteiro, a pasta pessoal ou qualquer pasta que a contenha."""
    return path == Path(path.anchor) or Path.home().resolve().is_relative_to(path)


def owner_allowed_dirs() -> tuple[Path, ...]:
    """Le a lista do dono. Entrada relativa, ampla demais ou ilegivel e ignorada."""
    dirs: list[Path] = []
    for item in os.environ.get(ALLOWED_DIRS_ENV, "").split(os.pathsep):
        if not item.strip():
            continue
        try:
            path = Path(item.strip()).expanduser()
            if not path.is_absolute():
                continue
            path = path.resolve()
            if not is_too_broad(path):
                dirs.append(path)
        except (OSError, RuntimeError, ValueError):
            continue
    return tuple(dirs)
