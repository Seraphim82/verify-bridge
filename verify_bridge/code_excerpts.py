"""Trechos curtos de codigo para a verificadora, sem comentarios do criador.

Arquivo de codigo inteiro continua bloqueado no filtro cego. Um trecho so passa
quando: e de uma linguagem conhecida (nao configuracao), tem poucas linhas, esta
ligado a um criterio explicito do pedido (E1, E2...) e sai sem comentarios,
docstrings nem valores que parecam segredo. O trecho nao leva texto livre do
criador: so caminho, intervalo de linhas e criterio.

A remocao de comentarios e cuidadosa, mas nao e um compilador: em casos raros
(ex.: expressao regular com `//` em JavaScript) pode cortar um pedaco a mais.
"""

from __future__ import annotations

import io
import re
import tokenize
from dataclasses import dataclass
from pathlib import Path

MAX_LINES_PER_EXCERPT = 40
MAX_EXCERPTS = 5
MAX_TOTAL_LINES = 120
MAX_LINE_CHARS = 240
MAX_SOURCE_BYTES = 1024 * 1024
CRITERION_RE = re.compile(r"^E([1-9][0-9]{0,2})$")


@dataclass(frozen=True)
class CodeExcerptRequest:
    """Pedido de trecho: arquivo, linhas (1 = primeira, inclusivas) e criterio."""

    path: Path
    start_line: int
    end_line: int
    criterion: str


@dataclass(frozen=True)
class _Lang:
    name: str
    line: tuple[str, ...] = ()
    block: tuple[tuple[str, str], ...] = ()
    quotes: tuple[str, ...] = ('"', "'")
    multiline_quotes: tuple[str, ...] = ()
    hash_needs_space: bool = False


_C = (("/*", "*/"),)
_JS = _Lang("javascript", ("//",), _C, ('"', "'"), ("`",))
_TS = _Lang("typescript", ("//",), _C, ('"', "'"), ("`",))
_HASH = ("#",)

LANGUAGES: dict[str, _Lang] = {
    ".py": _Lang("python", _HASH),
    ".pyi": _Lang("python", _HASH),
    ".rb": _Lang("ruby", _HASH),
    ".sh": _Lang("shell", _HASH, hash_needs_space=True),
    ".bash": _Lang("shell", _HASH, hash_needs_space=True),
    ".zsh": _Lang("shell", _HASH, hash_needs_space=True),
    ".fish": _Lang("shell", _HASH, hash_needs_space=True),
    ".r": _Lang("r", _HASH),
    ".pl": _Lang("perl", _HASH),
    ".ps1": _Lang("powershell", _HASH, (("<#", "#>"),)),
    ".js": _JS, ".mjs": _JS, ".cjs": _JS, ".jsx": _JS,
    ".ts": _TS, ".tsx": _TS, ".mts": _TS, ".cts": _TS,
    ".java": _Lang("java", ("//",), _C),
    ".kt": _Lang("kotlin", ("//",), _C), ".kts": _Lang("kotlin", ("//",), _C),
    ".go": _Lang("go", ("//",), _C, ('"', "'"), ("`",)),
    ".rs": _Lang("rust", ("//",), _C, ('"',)),
    ".c": _Lang("c", ("//",), _C), ".h": _Lang("c", ("//",), _C),
    ".cc": _Lang("c++", ("//",), _C), ".cpp": _Lang("c++", ("//",), _C),
    ".cxx": _Lang("c++", ("//",), _C), ".hh": _Lang("c++", ("//",), _C),
    ".hpp": _Lang("c++", ("//",), _C),
    ".cs": _Lang("c#", ("//",), _C),
    ".swift": _Lang("swift", ("//",), _C, ('"',)),
    ".scala": _Lang("scala", ("//",), _C),
    ".dart": _Lang("dart", ("//",), _C),
    ".php": _Lang("php", ("//", "#"), _C),
    ".lua": _Lang("lua", ("--",), (("--[[", "]]"),)),
    ".sql": _Lang("sql", ("--",), _C),
    ".css": _Lang("css", (), _C), ".less": _Lang("less", ("//",), _C),
    ".scss": _Lang("scss", ("//",), _C), ".sass": _Lang("sass", ("//",), _C),
    ".vue": _Lang("vue", ("//",), (*_C, ("<!--", "-->")), ('"', "'"), ("`",)),
    ".svelte": _Lang("svelte", ("//",), (*_C, ("<!--", "-->")), ('"', "'"), ("`",)),
}

# Valores que parecem segredo viram [removido] (protecao extra; arquivos
# sensiveis ja sao barrados antes).
_SECRET_ASSIGN_RE = re.compile(
    r"""(?ix)
    ((?:api[_-]?key|apikey|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key|client[_-]?secret)
     [\w-]*["']?\s*(?::=|=>|=|:)\s*)
    (["'`])(?:(?!\2).){4,}\2
    """
)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|xox[abpr]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")


class ExcerptError(ValueError):
    """Trecho recusado (o motivo vai para o relatorio local)."""


def language_for(path: Path) -> _Lang | None:
    return LANGUAGES.get(path.suffix.lower())


def strip_comments(source: str, lang: _Lang) -> list[str]:
    """Devolve as linhas do arquivo inteiro com comentarios trocados por espaco.

    Linhas que eram so comentario ficam vazias. O numero de linhas nao muda,
    para o intervalo pedido continuar valendo.
    """
    if lang.name == "python":
        try:
            return _strip_python(source)
        except (tokenize.TokenError, IndentationError, SyntaxError):
            pass  # arquivo com erro de sintaxe: cai no leitor generico
    return _strip_generic(source, lang)


def _strip_python(source: str) -> list[str]:
    lines = source.split("\n")
    spans: list[tuple[tuple[int, int], tuple[int, int]]] = []
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    skip = {tokenize.NL, tokenize.COMMENT, tokenize.ENCODING}
    prev_sig = None
    for index, tok in enumerate(tokens):
        if tok.type == tokenize.COMMENT:
            spans.append((tok.start, tok.end))
            continue
        if tok.type == tokenize.STRING and prev_sig in (None, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
            following = next((t for t in tokens[index + 1 :] if t.type not in skip), None)
            if following is None or following.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                spans.append((tok.start, tok.end))  # docstring ou string solta
        if tok.type not in skip:
            prev_sig = tok.type
    return _blank_spans(lines, spans)


def _blank_spans(lines: list[str], spans: list[tuple[tuple[int, int], tuple[int, int]]]) -> list[str]:
    out = [list(line) for line in lines]
    for (srow, scol), (erow, ecol) in spans:
        for row in range(srow, erow + 1):
            if row - 1 >= len(out):
                break
            chars = out[row - 1]
            start = scol if row == srow else 0
            end = ecol if row == erow else len(chars)
            for col in range(start, min(end, len(chars))):
                chars[col] = " "
    return ["".join(chars) for chars in out]


def _strip_generic(source: str, lang: _Lang) -> list[str]:
    out: list[str] = []
    i, n = 0, len(source)
    quote: str | None = None
    block_end: str | None = None
    while i < n:
        ch = source[i]
        if block_end is not None:
            if source.startswith(block_end, i):
                out.append(" " * len(block_end))
                i += len(block_end)
                block_end = None
            else:
                out.append("\n" if ch == "\n" else " ")
                i += 1
            continue
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n and source[i + 1] != "\n":
                out.append(source[i + 1])
                i += 2
                continue
            if ch == quote or (ch == "\n" and quote not in lang.multiline_quotes):
                quote = None  # string de uma linha nao atravessa a quebra
            i += 1
            continue
        opened = next((pair for pair in lang.block if source.startswith(pair[0], i)), None)
        if opened is not None:
            out.append(" " * len(opened[0]))
            i += len(opened[0])
            block_end = opened[1]
            continue
        marker = next((m for m in lang.line if source.startswith(m, i)), None)
        if marker is not None and not (lang.hash_needs_space and i > 0 and not source[i - 1].isspace()):
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch in lang.quotes or ch in lang.multiline_quotes:
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out).split("\n")


def redact_secrets(line: str) -> str:
    line = _SECRET_ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[removido]{m.group(2)}", line)
    return _SECRET_TOKEN_RE.sub("[removido]", line)


def build_excerpt(request: CodeExcerptRequest, real: Path) -> tuple[str, _Lang, int]:
    """Le o arquivo ja conferido e devolve (texto numerado, linguagem, linhas mantidas)."""
    lang = language_for(real)
    if lang is None:
        raise ExcerptError(f"trecho so vale para codigo de linguagem conhecida, nao '{real.suffix or '(sem extensao)'}'")
    start, end = request.start_line, request.end_line
    if start < 1 or end < start:
        raise ExcerptError("intervalo de linhas invalido")
    if end - start + 1 > MAX_LINES_PER_EXCERPT:
        raise ExcerptError(f"trecho acima de {MAX_LINES_PER_EXCERPT} linhas")
    try:
        with real.open("rb") as stream:
            data = stream.read(MAX_SOURCE_BYTES + 1)
    except OSError as exc:
        raise ExcerptError("arquivo inacessivel") from exc
    if len(data) > MAX_SOURCE_BYTES:
        raise ExcerptError("arquivo de codigo grande demais para tirar trecho")
    if b"\x00" in data:
        raise ExcerptError("arquivo binario")
    source = data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    total = source.count("\n") + (0 if source.endswith("\n") else 1)
    if start > total:
        raise ExcerptError(f"o arquivo tem so {total} linhas")
    end = min(end, total)
    original = source.split("\n")[start - 1 : end]
    if any(_PRIVATE_KEY_RE.search(line) for line in original):
        raise ExcerptError("trecho contem chave privada")

    stripped = strip_comments(source, lang)[start - 1 : end]
    kept: list[str] = []
    for number, (before, after) in enumerate(zip(original, stripped), start=start):
        text = after.rstrip()
        if not text.strip():
            continue  # linha vazia ou que era so comentario
        text = redact_secrets(text)
        if len(text) > MAX_LINE_CHARS:
            text = text[:MAX_LINE_CHARS] + " [linha cortada]"
        kept.append(f"{number:>5} | {text}")
    if not kept:
        raise ExcerptError("trecho sem codigo depois de tirar os comentarios")
    return "\n".join(kept), lang, len(kept)
