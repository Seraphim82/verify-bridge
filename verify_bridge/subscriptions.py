"""Conectores por ASSINATURA (sem chave de API).

Usa os programas oficiais de cada assinatura, que ja guardam o login do usuario:

- Claude Pro/Max ........ Claude Code  (`claude`)
- Google (Gemini) ....... Antigravity  (`agy`)  -- o Gemini CLI nao aceita mais
                                                  login de conta pessoal
- ChatGPT Plus/Pro ...... Codex CLI    (`codex`)

Regras de seguranca e de cegueira:
- As chaves de API conhecidas sao REMOVIDAS do ambiente do processo filho, para
  a cobranca ir para a assinatura e nunca para uma API por engano.
- O verificador roda numa pasta temporaria, so com os arquivos ja filtrados e
  renomeados (REF-1.png, OUT-1.png). A pasta sozinha NAO isola: quem impede ler
  o resto do disco sao as opcoes de cada programa (ver scripts/teste_isolamento.py).
- Antigravity: o bloqueio observado vem da recusa automatica do modo sem tela e
  depende das permissoes do usuario.
- Codex: perfil de permissao proprio (so a pasta temporaria e o minimo do
  sistema), aplicado pelo sandbox do sistema. O AGENTS.md pessoal ainda entra no
  contexto: o Codex nao tem opcao para desliga-lo.
- No Claude Code, `--setting-sources ""` impede que hooks, memorias e CLAUDE.md
  do usuario entrem no contexto do verificador.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .adapters import CREATOR_DEFAULT_SYSTEM_PROMPT, _run_cancellable
from .models import (
    AdapterError,
    CorrectionPrompt,
    CreatorSubmission,
    VerificationPacket,
    VerificationReport,
)
from .packet import render_raw_packet_text
from .sanitizer import is_sensitive_path

# ---------------------------------------------------------------------------
# Catalogo das ferramentas de assinatura
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SubscriptionTool:
    """Descreve como acionar o programa oficial de uma assinatura."""

    id: str
    label: str
    plan: str
    binary: str
    strip_env: tuple[str, ...]
    chat_url: str
    login_hint: str
    build_verifier_argv: Callable[[str, list[str], str], tuple[list[str], str | None]]
    build_creator_argv: Callable[[str, str], tuple[list[str], str | None]]


def _claude_verifier(prompt: str, files: list[str], model: str) -> tuple[list[str], str | None]:
    argv = [
        "claude", "-p",
        # `--restricted` prende a leitura a pasta temporaria. NAO usar
        # `--allowedTools Read`: sem caminho, libera ler o computador inteiro.
        "--restricted",
        "--strict-mcp-config",
        "--setting-sources", "",
        "--no-session-persistence",
        "--tools", "Read",
        "--disallowedTools", "mcp__*",
        "--permission-mode", "dontAsk",
    ]
    if model:
        argv += ["--model", model]
    return argv, prompt  # prompt via stdin


def _claude_creator(prompt: str, model: str) -> tuple[list[str], str | None]:
    argv = [
        "claude", "-p",
        # Mesma regra do verificador: sem `--allowedTools`. `acceptEdits` so
        # aprova sozinho edicoes dentro da pasta de trabalho.
        "--restricted",
        "--strict-mcp-config",
        "--setting-sources", "",
        "--no-session-persistence",
        "--tools", "Read,Edit,Write",
        "--disallowedTools", "mcp__*",
        "--permission-mode", "acceptEdits",
    ]
    if model:
        argv += ["--model", model]
    return argv, prompt


def _agy_verifier(prompt: str, files: list[str], model: str) -> tuple[list[str], str | None]:
    argv = ["agy", "--mode", "plan", "--disable-slash-commands"]
    if model:
        argv += ["--model", model]
    return argv + ["-p", prompt], None


def _agy_creator(prompt: str, model: str) -> tuple[list[str], str | None]:
    argv = ["agy", "--mode", "accept-edits", "--disable-slash-commands"]
    if model:
        argv += ["--model", model]
    return argv + ["-p", prompt], None


# Caminhos para fora do sandbox: conectores da conta, navegador, plugins e hooks.
CODEX_DISABLED_FEATURES = (
    "apps", "plugins", "hooks", "browser_use", "browser_use_external", "in_app_browser",
    "computer_use", "image_generation", "multi_agent",
)


def _codex_base(access: str) -> list[str]:
    """`codex exec` preso a pasta temporaria. `access`: "read" ou "write" nessa pasta.

    NAO usar `--sandbox read-only` nem `workspace-write`: os dois deixam LER o
    computador inteiro. Opcao que a versao instalada nao conheca da erro, e a
    ponte nao repete sem a protecao.
    """
    found = shutil.which("codex")
    # Pelo caminho real: no perfil fechado, o auxiliar do Codex (abrir imagem, editar
    # arquivo) nao consegue se executar atraves de atalhos.
    program = os.path.realpath(found) if found else "codex"
    rules: dict[str, object] = {":minimal": "read", ":workspace_roots": {".": access}}
    if os.name != "nt":
        rules.update({"/tmp": "none", "/private/tmp": "none"})
    if found:
        real = Path(program)
        # Instalado pelo npm, o programa de verdade fica num pacote vizinho.
        npm = next((p for p in real.parents if p.name == "@openai"), None)
        rules[str(npm or real)] = "read"

    def toml(value: object) -> str:
        if isinstance(value, dict):
            return "{" + ",".join(f"{json.dumps(k)}={toml(v)}" for k, v in value.items()) + "}"
        return json.dumps(value, ensure_ascii=False)

    argv = [
        program, "exec", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
        "-c", 'default_permissions="verify-bridge"',
        "-c", f"permissions.verify-bridge.filesystem={toml(rules)}",
        "-c", 'approval_policy="never"',
        "-c", 'web_search="disabled"',
        "-c", "project_doc_max_bytes=0",
        "-c", "skills.include_instructions=false",
    ]
    for feature in CODEX_DISABLED_FEATURES:
        argv += ["--disable", feature]
    return argv


# O Codex ve preta a imagem de fundo transparente com letra escura e ja aprovou
# uma errada assim, completando com o que o pedido dizia.
CODEX_IMAGE_RULE = (
    "\n\nREGRA ADICIONAL: se nao conseguir ler ou ver com clareza algo que um criterio exige "
    "(ex.: imagem escura, transparente ou ilegivel), marque esse criterio como nao atendido e diga "
    "isso na falha. Nunca complete com o que o pedido diz."
)


def _codex_verifier(prompt: str, files: list[str], model: str) -> tuple[list[str], str | None]:
    argv = _codex_base("read")
    images = [f for f in files if Path(f).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}]
    for f in images:
        argv += ["-i", f]
    if images:
        prompt += CODEX_IMAGE_RULE
    if model:
        argv += ["-m", model]
    return argv, prompt  # via stdin: `-i` aceita varios arquivos e engoliria o pedido


def _codex_creator(prompt: str, model: str) -> tuple[list[str], str | None]:
    argv = _codex_base("write")
    if model:
        argv += ["-m", model]
    return argv, prompt


TOOLS: dict[str, SubscriptionTool] = {
    "claude": SubscriptionTool(
        id="claude",
        label="Claude (Claude Code)",
        plan="Claude Pro / Max",
        binary="claude",
        strip_env=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
        chat_url="https://claude.ai/new",
        login_hint="Abre a pagina de login do Claude no navegador.",
        build_verifier_argv=_claude_verifier,
        build_creator_argv=_claude_creator,
    ),
    "antigravity": SubscriptionTool(
        id="antigravity",
        label="Google Gemini (Antigravity)",
        plan="Conta Google / Google AI Pro",
        binary="agy",
        strip_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        chat_url="https://gemini.google.com/app",
        login_hint="Abre a janela de login do Antigravity.",
        build_verifier_argv=_agy_verifier,
        build_creator_argv=_agy_creator,
    ),
    "codex": SubscriptionTool(
        id="codex",
        label="ChatGPT (Codex)",
        plan="ChatGPT Plus / Pro",
        binary="codex",
        strip_env=("OPENAI_API_KEY",),
        chat_url="https://chatgpt.com/",
        login_hint="Abre a pagina de login do ChatGPT no navegador.",
        build_verifier_argv=_codex_verifier,
        build_creator_argv=_codex_creator,
    ),
}

INSTALL_URLS: dict[str, str] = {
    "claude": "https://claude.com/claude-code",
    "antigravity": "https://antigravity.google",
    "codex": "https://developers.openai.com/codex/cli",
}


def get_tool(tool_id: str) -> SubscriptionTool:
    tool = TOOLS.get(tool_id)
    if tool is None:
        raise AdapterError(f"Assinatura desconhecida: {tool_id}")
    return tool


def subscription_env(tool: SubscriptionTool, base: dict[str, str] | None = None) -> dict[str, str]:
    """Ambiente do processo filho sem as chaves de API daquela plataforma."""
    env = dict(os.environ if base is None else base)
    for key in tool.strip_env:
        env.pop(key, None)
    return env


# ---------------------------------------------------------------------------
# Deteccao: instalado? logado?
# ---------------------------------------------------------------------------


@dataclass
class _StatusCache:
    ttl_seconds: float = 30.0
    lock: threading.Lock = field(default_factory=threading.Lock)
    data: dict[str, tuple[float, dict]] = field(default_factory=dict)


_CACHE = _StatusCache()


def _resolve(argv: list[str]) -> list[str]:
    """Caminho completo do programa. Necessario no Windows, onde `claude`/`codex`
    costumam ser `claude.cmd`/`codex.cmd` e o sistema nao os acha so pelo nome."""
    return [shutil.which(argv[0]) or argv[0], *argv[1:]]


def _quick(argv: list[str], env: dict[str, str], timeout: float = 20.0) -> subprocess.CompletedProcess[str] | None:
    argv = _resolve(argv)
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=env,
            cwd=tempfile.gettempdir(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def check_status(tool_id: str, *, use_cache: bool = True) -> dict:
    """Retorna {id, label, plan, installed, logged_in, detail, chat_url, install_url}."""
    if use_cache:
        with _CACHE.lock:
            hit = _CACHE.data.get(tool_id)
            if hit and time.monotonic() - hit[0] < _CACHE.ttl_seconds:
                return dict(hit[1])

    tool = get_tool(tool_id)
    info: dict = {
        "id": tool.id,
        "label": tool.label,
        "plan": tool.plan,
        "installed": False,
        "logged_in": False,
        "detail": "",
        "chat_url": tool.chat_url,
        "install_url": INSTALL_URLS.get(tool.id, ""),
        "login_hint": tool.login_hint,
    }
    if shutil.which(tool.binary) is None:
        info["detail"] = "Programa nao instalado neste computador."
    else:
        info["installed"] = True
        env = subscription_env(tool)
        if tool.id == "claude":
            proc = _quick(["claude", "auth", "status"], env)
            try:
                st = json.loads(proc.stdout) if proc and proc.stdout.strip() else {}
            except json.JSONDecodeError:
                st = {}
            if st.get("loggedIn") and st.get("authMethod") == "claude.ai":
                info["logged_in"] = True
                info["detail"] = "Logado com a assinatura."
            elif st.get("loggedIn"):
                info["detail"] = "Logado via API (Console), nao pela assinatura."
            else:
                info["detail"] = "Instalado, mas sem login."
        elif tool.id == "antigravity":
            proc = _quick(["agy", "models"], env)
            if proc is not None and proc.returncode == 0:
                info["logged_in"] = True
                info["detail"] = "Logado com a conta Google."
            else:
                info["detail"] = "Instalado, mas sem login."
        elif tool.id == "codex":
            proc = _quick(["codex", "login", "status"], env)
            if proc is not None and proc.returncode == 0:
                info["logged_in"] = True
                info["detail"] = "Logado com a conta ChatGPT."
            else:
                info["detail"] = "Instalado, mas sem login."

    with _CACHE.lock:
        _CACHE.data[tool_id] = (time.monotonic(), dict(info))
    return info


def check_all_status(*, use_cache: bool = True) -> list[dict]:
    return [check_status(t, use_cache=use_cache) for t in TOOLS]


def invalidate_status_cache() -> None:
    with _CACHE.lock:
        _CACHE.data.clear()


def start_login(tool_id: str) -> dict:
    """Dispara o login oficial da assinatura (abre navegador ou janela de login).

    Nao espera terminar: a tela consulta o status de novo depois.
    """
    tool = get_tool(tool_id)
    invalidate_status_cache()
    if shutil.which(tool.binary) is None:
        url = INSTALL_URLS.get(tool.id, "")
        if url:
            webbrowser.open(url)
        return {"started": False, "message": f"{tool.label} nao esta instalado. Abri a pagina de instalacao.", "url": url}

    env = subscription_env(tool)
    if tool.id == "claude":
        argv = ["claude", "auth", "login", "--claudeai"]
    elif tool.id == "codex":
        argv = ["codex", "login"]
    else:  # antigravity: o login acontece na primeira abertura interativa do agy
        if platform.system() == "Darwin":
            subprocess.Popen(["open", "-a", "Terminal", shutil.which("agy") or "agy"])  # noqa: S603,S607
            return {"started": True, "message": "Abri a janela de login do Antigravity. Entre com sua conta Google e feche a janela.", "url": ""}
        return {"started": False, "message": "Abra o programa 'agy' uma vez para entrar com sua conta Google.", "url": INSTALL_URLS["antigravity"]}

    log_path = Path(tempfile.gettempdir()) / f"verify-bridge-login-{tool.id}.log"
    log = log_path.open("w", encoding="utf-8")
    subprocess.Popen(  # noqa: S603
        _resolve(argv),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=tempfile.gettempdir(),
        start_new_session=(os.name != "nt"),
    )
    return {"started": True, "message": tool.login_hint + " Conclua o login no navegador e volte para esta tela.", "url": ""}


# ---------------------------------------------------------------------------
# Agentes
# ---------------------------------------------------------------------------

VERIFIER_FILE_INSTRUCTION = (
    "ARQUIVOS PARA ANALISAR (estao na pasta atual; abra cada um antes de avaliar): {files}\n"
    "Responda SOMENTE com o objeto JSON pedido, sem texto antes ou depois."
)


@dataclass(frozen=True)
class SubscriptionVerifier:
    """Verificador cego usando o programa oficial da assinatura (sem API)."""

    tool_id: str
    model: str = ""
    timeout_seconds: float = 600.0
    cancel_event: threading.Event | None = None

    def verify(
        self,
        packet: VerificationPacket,
        system_prompt: str,
        *,
        repair_instruction: str | None = None,
    ) -> str:
        tool = get_tool(self.tool_id)
        if shutil.which(tool.binary) is None:
            raise AdapterError(f"{tool.label} nao esta instalado neste computador.")

        with tempfile.TemporaryDirectory(prefix="verify-bridge-sub-") as tmp:
            workdir = Path(tmp)
            names: list[str] = []
            for art in packet.artifacts:
                name = f"{art.label}{art.path.suffix.lower()}"
                (workdir / name).write_bytes(art.read_bytes())
                names.append(name)

            sys_text = system_prompt if not repair_instruction else f"{system_prompt}\n\n{repair_instruction}"
            prompt = f"{sys_text}\n\n---\n\n{render_raw_packet_text(packet)}"
            if names:
                prompt += "\n" + VERIFIER_FILE_INSTRUCTION.format(files=", ".join(names))

            argv, stdin_data = tool.build_verifier_argv(prompt, [str(workdir / n) for n in names], self.model)
            proc = _run_tool(tool, argv, stdin_data, str(workdir), self.timeout_seconds, self.cancel_event, "verificador")
            return proc.stdout


@dataclass(frozen=True)
class SubscriptionCreator:
    """Criador usando o programa oficial da assinatura.

    Trabalha numa pasta temporaria com copias. So as entregas voltam para o
    lugar, e apenas quando o programa termina sem erro.
    """

    tool_id: str
    workdir: Path
    model: str = ""
    timeout_seconds: float = 900.0
    cancel_event: threading.Event | None = None

    def revise(
        self,
        correction: CorrectionPrompt,
        previous_submission: CreatorSubmission,
        report: VerificationReport,
    ) -> CreatorSubmission:
        tool = get_tool(self.tool_id)
        if shutil.which(tool.binary) is None:
            raise AdapterError(f"{tool.label} nao esta instalado neste computador.")

        originals = [Path(p) for p in previous_submission.deliverable_files]
        if not originals:
            raise AdapterError("Nenhum arquivo de entrega informado para o criador corrigir.")

        with tempfile.TemporaryDirectory(prefix="verify-bridge-criador-") as tmp:
            sandbox = Path(tmp)
            deliverables = _copy_deliverables(originals, sandbox)
            references = _copy_references(previous_submission.reference_files, sandbox)

            def names(paths: list[Path]) -> str:
                return ", ".join(p.relative_to(sandbox).as_posix() for p in paths) or "(nenhum)"

            prompt = (
                f"{CREATOR_DEFAULT_SYSTEM_PROMPT}\n\n"
                f"{correction.prompt_text}\n\n"
                f"ARQUIVOS DE ENTREGA (edite estes arquivos diretamente, na pasta atual): "
                f"{names([copy for _, copy in deliverables])}\n"
                f"ARQUIVOS DE REFERENCIA (somente leitura): {names(references)}\n"
                "Nao crie arquivos novos alem das entregas. Ao terminar, responda apenas: PRONTO."
            )
            argv, stdin_data = tool.build_creator_argv(prompt, self.model)
            _run_tool(tool, argv, stdin_data, str(sandbox), self.timeout_seconds, self.cancel_event, "criador")
            _bring_back(deliverables)
        return previous_submission


_REFERENCE_DIR = "_referencias"


def _copy_deliverables(originals: list[Path], sandbox: Path) -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = []
    used = {_REFERENCE_DIR}
    for original in originals:
        if not original.is_file():
            raise AdapterError(f"Entrega nao encontrada: {original.name}")
        if is_sensitive_path(original, original.resolve()):
            raise AdapterError(f"Entrega em arquivo ou pasta sensivel, nao enviada: {original.name}")
        # Minusculas: no macOS e no Windows "A.txt" e "a.txt" sao o mesmo arquivo.
        if original.name.lower() in used:
            raise AdapterError(f"Duas entregas com o mesmo nome: {original.name}")
        used.add(original.name.lower())
        copy = sandbox / original.name
        shutil.copyfile(original, copy)
        pairs.append((original, copy))
    return pairs


def _copy_references(originals: tuple[Path, ...], sandbox: Path) -> list[Path]:
    """Referencias ausentes ou sensiveis ficam de fora."""
    copies: list[Path] = []
    for index, original in enumerate(map(Path, originals), start=1):
        if not original.is_file() or is_sensitive_path(original, original.resolve()):
            continue
        (sandbox / _REFERENCE_DIR).mkdir(exist_ok=True)
        copy = sandbox / _REFERENCE_DIR / f"{index}_{original.name}"
        shutil.copyfile(original, copy)
        copies.append(copy)
    return copies


def _bring_back(pairs: list[tuple[Path, Path]]) -> None:
    """Confere todas as entregas antes de gravar qualquer uma."""
    for original, copy in pairs:
        if copy.is_symlink() or not copy.is_file():
            raise AdapterError(f"O criador removeu ou trocou a entrega {original.name}. Nada foi alterado.")
    for original, copy in pairs:
        data = copy.read_bytes()
        if data != original.read_bytes():
            original.write_bytes(data)


def _run_tool(
    tool: SubscriptionTool,
    argv: list[str],
    stdin_data: str | None,
    cwd: str,
    timeout_seconds: float,
    cancel_event: threading.Event | None,
    role: str,
) -> subprocess.CompletedProcess[str]:
    argv = _resolve(argv)
    try:
        proc = _run_cancellable(
            argv,
            stdin_data=stdin_data,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            env=subscription_env(tool),
        )
    except subprocess.TimeoutExpired as exc:
        raise AdapterError(f"{tool.label} ({role}) excedeu {timeout_seconds:.0f}s sem responder.") from exc
    except OSError as exc:
        raise AdapterError(f"Falha ao abrir {tool.label} ({role}): {exc}") from exc

    if proc.returncode != 0:
        detail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[:400]
        if "unknown option" in detail.lower() and "--restricted" in detail:
            # Nunca repetir sem a protecao: melhor falhar e pedir atualizacao.
            raise AdapterError(
                f"{tool.label} desatualizado: a verificacao isolada precisa da versao 2.1.248 "
                f"ou mais nova. No Terminal, rode: claude update ({detail})"
            )
        if tool.id == "codex" and any(
            k in detail.lower()
            for k in ("unexpected argument", "unknown configuration field", "unknown feature", "unknown variant")
        ):
            raise AdapterError(
                f"{tool.label}: esta versao nao aceita as opcoes da verificacao isolada (testada na "
                f"0.179.0). Atualize o Codex e tente de novo. ({detail})"
            )
        if any(k in detail.lower() for k in ("not logged in", "/login", "login", "unauthorized", "authenticate")):
            raise AdapterError(f"{tool.label}: e preciso fazer login. Use o botao 'Entrar' na tela. ({detail})")
        raise AdapterError(f"{tool.label} ({role}) retornou codigo {proc.returncode}: {detail}")
    return proc
