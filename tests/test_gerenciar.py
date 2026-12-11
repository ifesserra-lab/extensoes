"""Coleta de participações: uma falha do SRC nunca pode virar "zero" (sem rede)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeout

from src_etl import cli_part
from src_etl.etl import gerenciar as g
from src_etl.etl.models import AcaoParticipacoes

PROC = "23158.001293/2024-30"
URL_OK = f"{g.GER_ACAO}?num_processo=23158.001293%2F2024-30"


class PaginaFalsa:
    """O mínimo de Page que `_abrir_processo` e `_processar_lista` usam."""

    def __init__(self, url_final: str = URL_OK, status: int = 200, tabelas: int = 1):
        self._url_final, self._status, self._tabelas = url_final, status, tabelas
        self.url = ""
        self.pedidos: list[str] = []

    async def goto(self, url, **_):
        self.pedidos.append(url)
        self.url = self._url_final
        return SimpleNamespace(status=self._status, ok=self._status < 400)

    def locator(self, _seletor):
        async def count():
            return self._tabelas
        return SimpleNamespace(count=count)

    async def wait_for_timeout(self, _ms):
        pass


def _abrir(pagina: PaginaFalsa) -> None:
    asyncio.run(g._abrir_processo(pagina, PROC))


def test_abrir_processo_usa_endereco_direto():
    pagina = PaginaFalsa()
    _abrir(pagina)
    assert pagina.pedidos == [URL_OK]


@pytest.mark.parametrize("pagina", [
    PaginaFalsa(url_final="https://src.ifes.edu.br/src/login.xhtml;jsessionid=ABC"),
    PaginaFalsa(url_final="https://src.ifes.edu.br/src/pages/expired.xhtml"),
    PaginaFalsa(url_final=g.GER_ACAO),                                   # busca não aplicada
    PaginaFalsa(url_final=f"{g.GER_ACAO}?num_processo=23158.000001%2F2020-00"),  # outro processo
    PaginaFalsa(status=500),
    PaginaFalsa(tabelas=0),
])
def test_abrir_processo_falha_em_vez_de_dar_zero(pagina):
    with pytest.raises(g.FalhaDeColeta):
        _abrir(pagina)


def test_erro_de_sessao_nao_expoe_o_jsessionid():
    with pytest.raises(g.FalhaDeColeta) as e:
        _abrir(PaginaFalsa(url_final="https://src.ifes.edu.br/src/login.xhtml;jsessionid=ABC"))
    assert "ABC" not in str(e.value)


# ------------------------------------------------------------------ novas tentativas
def _simular(monkeypatch, falhas: dict[str, int]):
    """`_coletar_processo` falha N vezes por processo antes de dar certo."""
    chamadas: list[tuple[int, str]] = []

    async def falso(pagina, proc, _log):
        chamadas.append((id(pagina), proc))
        if falhas.get(proc, 0) > 0:
            falhas[proc] -= 1
            raise g.FalhaDeColeta("SRC fora do ar")
        return AcaoParticipacoes(processo=proc)

    monkeypatch.setattr(g, "_coletar_processo", falso)
    return chamadas


def _todos(paginas, processos, salvos):
    return asyncio.run(g._processar_todos(
        paginas, processos, lambda _m: None, lambda ap: salvos.append(ap.processo)))


def test_falha_passageira_e_recuperada(monkeypatch):
    _simular(monkeypatch, {"b": 2})
    salvos: list[str] = []
    assert set(_todos([PaginaFalsa(), PaginaFalsa()], ["a", "b", "c"], salvos)) == {"a", "b", "c"}
    assert sorted(salvos) == ["a", "b", "c"]


def test_rodada_final_usa_so_a_primeira_aba(monkeypatch):
    chamadas = _simular(monkeypatch, {"b": 3})   # esgota as 3 tentativas da 1ª rodada
    p1, p2 = PaginaFalsa(), PaginaFalsa()
    assert set(_todos([p1, p2], ["a", "b"], [])) == {"a", "b"}
    assert chamadas[-1] == (id(p1), "b")


def test_falha_permanente_levanta_e_preserva_o_que_deu_certo(monkeypatch):
    _simular(monkeypatch, {"b": 99})
    salvos: list[str] = []
    with pytest.raises(g.ColetaIncompleta) as e:
        _todos([PaginaFalsa()], ["a", "b", "c"], salvos)
    assert e.value.faltantes == ["b"]
    assert salvos == ["a", "c"]


def test_zero_de_verdade_nao_e_falha(monkeypatch):
    _simular(monkeypatch, {})
    assert _todos([PaginaFalsa()], ["a"], [])["a"].total_atividades == 0


# ------------------------------------------------------------------ CLI
def test_cli_sai_com_erro_se_a_coleta_for_incompleta(monkeypatch, capsys):
    """O workflow para aqui: sem código != 0, o que faltou sairia como zero."""
    def incompleta(*_a, **_k):
        raise g.ColetaIncompleta([PROC])

    monkeypatch.setattr(cli_part, "run_participacoes", incompleta)
    assert cli_part.main(["--processo", PROC]) == 2
    assert PROC in capsys.readouterr().err


# ------------------------------------------------------------------ login
class _PaginaDeLogin:
    """Fica lenta nas primeiras `falhas` tentativas; depois a sessão já está aberta."""

    def __init__(self, falhas: int):
        self.falhas = falhas

    async def goto(self, *_a, **_k):
        if self.falhas > 0:
            self.falhas -= 1
            raise PlaywrightTimeout("lento; fill('senha-secreta')")

    async def eval_on_selector_all(self, *_a):
        return 0


def test_login_tenta_de_novo_quando_o_src_esta_lento():
    asyncio.run(g._login(_PaginaDeLogin(falhas=2), "u", "s"))


def test_login_que_nunca_responde_falha_sem_expor_a_senha():
    with pytest.raises(RuntimeError) as e:
        asyncio.run(g._login(_PaginaDeLogin(falhas=9), "u", "s"))
    assert "secreta" not in str(e.value) and e.value.__context__ is None
