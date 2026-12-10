"""A formatura é o último semestre em que o egresso aparece nas planilhas."""

import openpyxl

from src_etl.dashboard.jornada import _carregar_formados, agregar_jornada


def _planilha(pasta, semestre, matriculas):
    wb = openpyxl.Workbook()
    wb.active.append(["Matrícula", "Nome", "Situação Matrícula", "Curso", "Desc_Forma_Ingresso_Matricula"])
    for m in matriculas:
        wb.active.append([m, "Fulano de Tal", "Formado", "Sistemas de Informação", "Ampla Concorrência"])
    wb.save(pasta / f"formados_{semestre}.xlsx")


def test_formatura_e_a_ultima_planilha(tmp_path):
    _planilha(tmp_path, "2020_1", ["20201BSI0001", "20161BSI0002"])
    _planilha(tmp_path, "2020_2", ["20201BSI0001"])
    _planilha(tmp_path, "2024_1", ["20201BSI0001"])
    form = _carregar_formados(tmp_path)
    assert form["20201BSI0001"]["ing"] == (2020, 1)
    assert form["20201BSI0001"]["form"] == (2024, 1)
    assert form["20161BSI0002"]["form"] == (2020, 1)


def _consolidado(*datas):
    return {"acoes": [{"Natureza": "Extensão", "Título ação": "Ação", "participacoes": [
        {"Nome": "Fulano de Tal", "tipo": "Público-alvo", "Início": d} for d in datas]}]}


def test_voltou_apos_formar_conta_qualquer_participacao_posterior(tmp_path):
    _planilha(tmp_path, "2020_1", ["20161BSI0002"])
    antes, depois = "10/03/2018", "10/08/2021"
    assert agregar_jornada(_consolidado(antes, depois), tmp_path)["apos_formar"] == 1
    assert agregar_jornada(_consolidado(antes), tmp_path)["apos_formar"] == 0
