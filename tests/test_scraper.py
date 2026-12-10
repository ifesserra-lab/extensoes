"""Lista pública de ações: coleta incompleta nunca passa por completa (sem rede)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeout

from src_etl import cli
from src_etl.etl import pipeline, scraper
from src_etl.etl.erros import FalhaDeColeta
from src_etl.etl.scraper import LinhaAcao


def _linhas(n: int) -> list[LinhaAcao]:
    return [LinhaAcao(acao_id=str(i), url_detalhe=None) for i in range(n)]


def _simular(monkeypatch, *respostas):
    """Cada passada pela consulta devolve (ou levanta) a próxima resposta."""
    fila = list(respostas)

    async def falso(_campus, **_):
        r = fila.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(scraper, "_coletar_uma_vez", falso)
    return fila


def _coletar(**kw):
    return asyncio.run(scraper.coletar_campus("Serra", **{"workers": 4, **kw}))


@pytest.mark.parametrize("texto, esperado", [
    ("Exibindo registros 1 até 10 - Total: 207 - Página: 1/21", (21, 207)),
    ("(1/3)", (3, None)),
    (None, (1, None)),
])
def test_ler_paginador(texto, esperado):
    assert scraper._ler_paginador(texto) == esperado


def test_coleta_completa_nao_repete(monkeypatch):
    fila = _simular(monkeypatch, (_linhas(207), 207), AssertionError("não devia repetir"))
    assert len(_coletar()) == 207
    assert len(fila) == 1


@pytest.mark.parametrize("falha", [
    (_linhas(197), 207),                       # uma página perdida
    (_linhas(206) + [LinhaAcao(None, None)], 207),   # linha sem id não conta
    FalhaDeColeta("a lista de ações não avançou para a página 3"),
    PlaywrightTimeout("SRC lento"),
])
def test_coleta_incompleta_tenta_de_novo(monkeypatch, falha):
    _simular(monkeypatch, falha, (_linhas(207), 207))
    assert len(_coletar()) == 207


def test_incompleta_em_todas_as_tentativas_falha(monkeypatch):
    _simular(monkeypatch, *[(_linhas(197), 207)] * scraper.TENTATIVAS)
    with pytest.raises(FalhaDeColeta, match="197 .* 207"):
        _coletar()


def test_limite_de_teste_aceita_coleta_parcial(monkeypatch):
    _simular(monkeypatch, (_linhas(5), 207))
    assert len(_coletar(workers=1, max_acoes=5)) == 5


# ------------------------------------------------------------------ detalhe da ação
def _detalhe(monkeypatch, *respostas):
    fila = list(respostas)

    def falso(_id, client):
        r = fila.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def sem_espera(_s):
        pass

    monkeypatch.setattr(pipeline, "fetch_detalhe", falso)
    monkeypatch.setattr(pipeline.asyncio, "sleep", sem_espera)
    return asyncio.run(pipeline._detalhe("108", None, lambda _m: None))


def test_detalhe_recupera_de_falha_passageira(monkeypatch):
    ok = {"Processo nº": "1/2026-00"}
    assert _detalhe(monkeypatch, httpx.ReadTimeout("lento"), {}, ok) == ok


def test_detalhe_que_nunca_vem_falha(monkeypatch):
    with pytest.raises(FalhaDeColeta, match="108"):
        _detalhe(monkeypatch, {}, {}, {})


# ------------------------------------------------------------------ CLI
def test_cli_sai_com_erro_se_a_coleta_for_incompleta(monkeypatch, capsys):
    def incompleta(*_a, **_k):
        raise FalhaDeColeta("Serra: 197 ações")

    monkeypatch.setattr(cli, "run", incompleta)
    assert cli.main(["--campus", "Serra"]) == 2
    assert "197" in capsys.readouterr().err
