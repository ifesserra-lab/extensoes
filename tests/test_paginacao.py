"""A paginação falha se as linhas não mudarem (sem rede)."""

from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeout

from src_etl.etl.erros import FalhaDeColeta
from src_etl.etl.paginacao import proxima_pagina


class _Elemento:
    def __init__(self, n: int = 1, **atributos):
        self.n, self.atributos, self.cliques = n, atributos, 0
        self.first = self

    async def count(self):
        return self.n

    async def get_attribute(self, nome):
        return self.atributos.get(nome)

    async def click(self):
        self.cliques += 1


class _Pagina:
    def __init__(self, botao: _Elemento, avanca: bool = True):
        self.botao, self.avanca, self.arg = botao, avanca, None

    def locator(self, seletor):
        return self.botao if "paginator" in seletor else _Elemento(**{"data-ri": "10"})

    async def wait_for_function(self, _js, arg, timeout):
        self.arg = arg
        if not self.avanca:
            raise PlaywrightTimeout("linhas iguais")


def _avancar(pagina):
    return asyncio.run(proxima_pagina(pagina, "#t"))


def test_avanca_comparando_o_indice_da_linha():
    pagina = _Pagina(_Elemento())
    assert _avancar(pagina) is True
    assert pagina.botao.cliques == 1
    assert pagina.arg == ["#t tbody tr", "10"]


@pytest.mark.parametrize("botao", [
    _Elemento(n=0), _Elemento(**{"class": "ui-paginator-next ui-state-disabled"})])
def test_ultima_pagina(botao):
    assert _avancar(_Pagina(botao)) is False
    assert botao.cliques == 0


def test_linhas_que_nao_mudam_sao_falha():
    with pytest.raises(FalhaDeColeta):
        _avancar(_Pagina(_Elemento(), avanca=False))
