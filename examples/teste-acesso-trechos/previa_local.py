"""Previa sem IA: mostra o que a verificadora receberia neste kit.

Uso, na pasta do verify-bridge:  python3 examples/teste-acesso-trechos/previa_local.py
Nao chama nenhuma IA e nao gasta cota.
"""

from __future__ import annotations

import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
sys.path.insert(0, str(KIT.parents[1]))

from verify_bridge.code_excerpts import CodeExcerptRequest  # noqa: E402
from verify_bridge.models import CreatorSubmission  # noqa: E402
from verify_bridge.packet import render_raw_packet_text  # noqa: E402
from verify_bridge.sanitizer import SanitizerConfig, collect_and_sanitize  # noqa: E402

PROJETO = KIT / "projeto"
PEDIDO = (KIT / "pedido.md").read_text(encoding="utf-8")


def rodada(titulo: str, **extra) -> tuple:
    sub = CreatorSubmission(markdown_text=PEDIDO, base_dir=PROJETO, **extra)
    packet, audit = collect_and_sanitize(sub, SanitizerConfig(allowed_dirs=(PROJETO,)))
    print(f"\n===== {titulo} =====")
    print(render_raw_packet_text(packet))
    for item in audit.rejected_files:
        print(f"BLOQUEADO: {Path(item.path).name}: {item.reason}")
    return packet, audit


packet, _ = rodada(
    "1. Entrega + trecho do codigo (deve passar, sem comentarios nem chave)",
    deliverable_files=(PROJETO / "resultado.txt",),
    code_excerpts=(CodeExcerptRequest(PROJETO / "desconto.py", 6, 21, "E1"),),
)
texto = render_raw_packet_text(packet)
vazou = [p for p in ("Justificativa", "docstring", "optei", "aplica 10%", "chave-falsa") if p in texto]

_, audit2 = rodada("2. Arquivo de codigo inteiro (deve ser bloqueado)", deliverable_files=(PROJETO / "desconto.py",))
_, audit3 = rodada(
    "3. Trecho sem criterio valido (deve ser bloqueado)",
    deliverable_files=(PROJETO / "resultado.txt",),
    code_excerpts=(CodeExcerptRequest(PROJETO / "desconto.py", 6, 21, "E9"),),
)

ok = not vazou and "COD-1" in texto and audit2.rejected_files and audit3.rejected_files
print("\nRESULTADO DA PREVIA:", "OK" if ok else f"PROBLEMA (vazou: {vazou})")
sys.exit(0 if ok else 1)
