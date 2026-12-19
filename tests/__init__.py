"""Suite de testes automatizados do verify-bridge."""

import os
import tempfile

# Pedidos de acesso de verdade (~/.verify-bridge) nunca entram nos testes.
_DADOS = tempfile.TemporaryDirectory(prefix="vb-dados-testes-")
os.environ["VERIFY_BRIDGE_HOME"] = _DADOS.name
