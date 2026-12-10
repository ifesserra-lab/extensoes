"""Sem as planilhas de formados (caso do CI), o painel mantém os últimos números."""

import pytest

from src_etl.dashboard.export_json import _manter_formados

FORMADOS = {"total_formados": 306, "em_ext_qualquer": 190}
ANTERIOR = {"formados": FORMADOS, "forproex": {"form_alc": 197, "n_form": 306, "tot": 201}}


@pytest.mark.parametrize("formados", [None, {"total_formados": 0}])
def test_sem_planilhas_mantem_o_ultimo_valor(formados):
    painel = {"formados": formados, "forproex": {"form_alc": 0, "n_form": 0, "tot": 207}}
    _manter_formados(painel, ANTERIOR)
    assert painel["formados"] == FORMADOS
    assert painel["forproex"] == {"form_alc": 197, "n_form": 306, "tot": 207}  # o resto é o novo


def test_com_planilhas_usa_o_valor_novo():
    novo = {"formados": {"total_formados": 400}, "forproex": {"form_alc": 0, "n_form": 400}}
    _manter_formados(novo, ANTERIOR)
    assert novo == {"formados": {"total_formados": 400}, "forproex": {"form_alc": 0, "n_form": 400}}


@pytest.mark.parametrize("anterior", [{}, {"formados": None, "forproex": None}])
def test_sem_valor_anterior_nao_quebra(anterior):
    painel = {"formados": None, "forproex": {"form_alc": 0, "n_form": 0}}
    _manter_formados(painel, anterior)
    assert painel == {"formados": None, "forproex": {"form_alc": 0, "n_form": 0}}
    _manter_formados({"formados": None, "forproex": None}, ANTERIOR)
