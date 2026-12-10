"""Erros da coleta no SRC."""


class FalhaDeColeta(RuntimeError):
    """O SRC não devolveu os dados (diferente de devolver uma lista vazia)."""
