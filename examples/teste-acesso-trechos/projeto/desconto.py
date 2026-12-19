"""Calculo de desconto da loja de teste do Verify Bridge.

Arquivo ficticio, feito so para testar os trechos de codigo.
"""

# Chave falsa: a ponte precisa trocar este valor por [removido].
API_KEY = "chave-falsa-de-teste-123"

LIMITE = 100.00
TAXA = 0.10


def calcular_desconto(valor: float) -> float:
    """Justificativa do criador: escolhi 10% porque o cliente pediu.

    Esta docstring NAO pode chegar na verificadora.
    """
    # Eu optei por >= para incluir os 100 reais exatos (comentario que deve sumir)
    if valor >= LIMITE:
        return round(valor * (1 - TAXA), 2)  # aplica 10%
    return round(valor, 2)


def tabela(valores: list[float]) -> str:
    linhas = ["valor | preco final"]
    for valor in valores:
        linhas.append(f"{valor:.2f} | {calcular_desconto(valor):.2f}")
    return "\n".join(linhas)


if __name__ == "__main__":
    print(tabela([50.0, 100.0, 250.0]))
