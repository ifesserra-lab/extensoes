"""Curadoria (spec 003): cada linha do contrato é uma asserção."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src_etl.curadoria import cli, pipeline
from src_etl.curadoria.models import CAMPOS_ACEITOS, tem_pii
from src_etl.dashboard.export_json import auditar_pii, exportar_api
from src_etl.etl.consolidar import consolidar

PROC = "23158.000916/2013-02"
ID_1 = "6f1c2b9e-0d3a-4c55-9a51-2f3c8e7d1a10"
ID_2 = "a0b7d4c1-5e2f-4f6a-8b3c-9d1e2f3a4b5c"
CPF = "123.456.789-09"


def _op(**kw) -> dict:
    return {"op_id": ID_1, "op": "set_field", "acao_id": "108", "processo": PROC, "field": "Campus",
            "old_value": "Vitória", "new_value": "Serra", "reason": "lotação correta",
            "author": "curador1", "created_at": "2026-12-10T12:00:00Z", **kw}


def _acao(**kw) -> dict:
    return {"acao_id": "108", "Processo nº": PROC, "Título ação": "Ação", "Natureza": "Extensão",
            "Tipo ação": "Projeto", "Coordenador(a)": "Fulana de Tal", "Campus": "Vitória",
            "Grande área conhecimento": "", "Área temática principal": "Educação",
            "Data de cadastro": "01/01/2013", **kw}


@pytest.fixture
def rodada(tmp_path):
    """Roda `aplicar` com as operações dadas, sobre a raspagem dada."""
    acoes, arquivo, rel = tmp_path / "serra", tmp_path / "curadoria.json", tmp_path / "rel.json"
    acoes.mkdir()

    def rodar(ops, *acoes_src, raspar: bool = True, texto: str | None = None):
        if ops is not None or texto is not None:
            arquivo.write_text(texto if texto is not None else
                               json.dumps({"format_version": 1, "operations": ops}), encoding="utf-8")
        if raspar:
            for a in acoes_src or (_acao(),):
                (acoes / f"acao_{a['acao_id']}.json").write_text(json.dumps(a), encoding="utf-8")
        pipeline.aplicar(acoes, arquivo, rel)
        return json.loads(rel.read_text(encoding="utf-8"))

    rodar.ler = lambda i="108": json.loads((acoes / f"acao_{i}.json").read_text(encoding="utf-8"))
    rodar.relatorio, rodar.arquivo, rodar.dir = rel, arquivo, tmp_path
    return rodar


# ------------------------------------------------------------------ desfechos
@pytest.mark.parametrize("no_src, desfecho, final", [
    ("Vitória", "applied", "Serra"),
    ("Serra", "already_matched", "Serra"),
    ("Vila Velha", "conflict", "Serra"),
])
def test_desfecho_conforme_o_src(rodada, no_src, desfecho, final):
    rel = rodada([_op()], _acao(Campus=no_src))
    [r] = rel["operations"]
    assert (r["outcome"], r["source_value"]) == (desfecho, no_src)
    assert rodada.ler()["Campus"] == final
    assert rel["counts"][desfecho] == 1 and sum(rel["counts"].values()) == 1


def test_acao_inexistente(rodada):
    [r] = rodada([_op(acao_id="999")])["operations"]
    assert r["outcome"] == "missing_record"


@pytest.mark.parametrize("ruim, motivo", [
    ({"processo": "23158.000001/2020-00"}, "processo divergente"),
    ({"field": "Título ação"}, "campo não aceito"),
    ({"new_value": "Serrra"}, "new_value não existe no SRC para este campo"),
    ({"field": "Grande área conhecimento", "new_value": "Astrologia"}, "new_value não existe no SRC para este campo"),
    ({"reason": f"CPF {CPF}"}, "dado pessoal"),
    ({"field": "Coordenador(a)", "new_value": "fulana@ifes.edu.br"}, "dado pessoal"),
    ({"old_value": "(27) 99999-8888"}, "dado pessoal"),
    ({"reason": "  "}, "valor inválido: reason"),
    ({"new_value": None}, "valor inválido: new_value"),
    ({"new_value": {"a": [1]}}, "valor inválido: new_value"),
    ({"acao_id": 108}, "valor inválido: acao_id"),
    ({"acao_id": "12345678901"}, "dado pessoal"),
    ({"op": "merge"}, "valor inválido: op"),
    ({"op_id": "x"}, "valor inválido: op_id"),
    ({"created_at": "ontem"}, "valor inválido: created_at"),
    ({"created_at": "2026-12-10T12:00:00"}, "valor inválido: created_at"),
    ({"created_at": 5}, "valor inválido: created_at"),
    ({"extra": "x"}, "campo desconhecido na operação"),
    ({CPF: "x"}, "dado pessoal"),
    ({"field": "Coordenador(a)", "new_value": "\ud800"}, "valor inválido: new_value"),
])
def test_operacao_invalida_nao_e_aplicada(rodada, ruim, motivo):
    [r] = rodada([_op(**ruim)])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", motivo)
    assert rodada.ler() == _acao()


@pytest.mark.parametrize("falta", ["reason", "op_id", "old_value", "processo"])
def test_campo_ausente(rodada, falta):
    op = _op()
    del op[falta]
    [r] = rodada([op])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", f"campo ausente: {falta}")


@pytest.mark.parametrize("bruta", [None, 1, "x", [], [[]]])
def test_operacao_que_nao_e_objeto(rodada, bruta):
    [r] = rodada([bruta])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", "operação mal formada")


def test_op_id_repetido_invalida_as_duas(rodada):
    rel = rodada([_op(), _op(field="Natureza", old_value="Extensão", new_value="Ensino", op_id=ID_1.upper())])
    assert [r["reason"] for r in rel["operations"]] == ["op_id repetido"] * 2
    assert rodada.ler() == _acao()


@pytest.mark.parametrize("datas, vence", [
    (("2026-12-10T12:00:00Z", "2026-12-11T12:00:00Z"), 1),
    (("2026-12-11T12:00:00Z", "2026-12-10T12:00:00Z"), 0),
    (("2026-12-10T12:00:00Z", "2026-12-10T09:00:00-03:00"), 1),   # mesmo instante: vale a última do arquivo
])
def test_mesmo_campo_vence_a_mais_recente(rodada, datas, vence):
    rel = rodada([_op(new_value="Serra", created_at=datas[0]),
                  _op(new_value="Cefor", created_at=datas[1], op_id=ID_2)])
    desfechos = [r["outcome"] for r in rel["operations"]]
    assert desfechos[vence] == "applied" and desfechos[1 - vence] == "superseded"
    assert [r["op_id"] for r in rel["operations"]] == [ID_1, ID_2]
    assert rodada.ler()["Campus"] == ("Serra", "Cefor")[vence]


def test_tres_no_mesmo_campo(rodada):
    ids = [ID_1, ID_2, "00000000-0000-4000-8000-000000000003"]
    rel = rodada([_op(op_id=i, new_value=v, created_at=f"2026-12-{d}T00:00:00Z")
                  for i, v, d in zip(ids, ("Serra", "Cefor", "Viana"), (12, 10, 11))])
    assert [(r["op_id"], r["outcome"]) for r in rel["operations"]] == [
        (ids[0], "applied"), (ids[1], "superseded"), (ids[2], "superseded")]
    assert rodada.ler()["Campus"] == "Serra"


def test_operacao_invalida_nao_atrapalha_as_outras(rodada):
    rel = rodada([None, _op(), _op(op_id=ID_2, field="Resumo")])
    assert [r["outcome"] for r in rel["operations"]] == ["invalid", "applied", "invalid"]
    assert rodada.ler()["Campus"] == "Serra"


def test_correcao_de_area_descarta_a_inferida(rodada):
    rodada([_op(field="Grande área conhecimento", old_value="", new_value="Engenharias")],
           _acao(**{"Grande área conhecimento (inferida)": "Outros"}))
    assert rodada.ler()["Grande área conhecimento"] == "Engenharias"
    assert "Grande área conhecimento (inferida)" not in rodada.ler()


def test_old_value_nulo_equivale_a_vazio(rodada):
    [r] = rodada([_op(field="Grande área conhecimento", old_value=None, new_value="Outros")])["operations"]
    assert r["outcome"] == "applied"


# ------------------------------------------------------------------ entradas ilegais
@pytest.mark.parametrize("nome", [
    "CPF", "Email", "E-mail", "nascimento", "Nasc.", "index", "todos", "Beltrana", "---", "李 小龙", "a" * 201,
    "Ana <b>Silva</b>", '<img src=x onerror="alert(1)">', 'Ana "Silva"', "Ana Silva\x00", "Ana\u202e Silva",
    "Ana & Silva", "../../etc/passwd", "=HYPERLINK(1)", "Ana Silva 2", "Ana -Silva", "Ana .",
])
def test_nome_ilegal(rodada, nome):
    """Derrubaria a exportação, sobrescreveria uma página ou levaria código ao site."""
    [r] = rodada([_op(field="Coordenador(a)", old_value="Fulana de Tal", new_value=nome)])["operations"]
    assert r["outcome"] == "invalid" and rodada.ler() == _acao()


@pytest.mark.parametrize("nome", ["João da Silva", "Ana D'Ávila", "Maria Sant’Anna", "José M. Pérez-Gil Jr.",
                                  "Joa\u0303o  da\u00a0Silva"])
def test_nome_legal(rodada, nome):
    [r] = rodada([_op(field="Coordenador(a)", old_value="Fulana de Tal", new_value=nome)])["operations"]
    assert r["outcome"] == "applied"
    auditar_pii(json.dumps(rodada.ler(), ensure_ascii=False))


@pytest.mark.parametrize("chave", ["reason", "author", "old_value", "new_value", "field", "op_id", "created_at"])
def test_texto_enorme_nao_prende_a_rodada(rodada, chave):
    [r] = rodada([_op(**{chave: "a" * 1_000_000})])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", "texto longo demais")


def test_retirar_correcao_de_area_devolve_a_inferida(rodada):
    original = _acao(**{"Grande área conhecimento (inferida)": "Outros"})
    rodada([_op(field="Grande área conhecimento", old_value="", new_value="Engenharias")], original)
    rodada([], raspar=False)
    assert rodada.ler() == original


# ------------------------------------------------------------------ arquivo
@pytest.mark.parametrize("texto, motivo", [
    ("{", "JSON inválido ou ilegível"),
    ("", "JSON inválido ou ilegível"),
    ("[" * 200_000, "JSON inválido ou ilegível"),
    ("[]", "estrutura inválida"),
    ('{"format_version": 1, "operations": [1], "operations": []}', "chave repetida"),
    ('{"format_version": 1, "operations": [{"reason": "' + CPF + '", "reason": "ok"}]}', "chave repetida"),
    ('{"operations": []}', "estrutura inválida"),
    ('{"format_version": 1, "operations": [], "x": 1}', "estrutura inválida"),
    ('{"format_version": 2, "operations": []}', "format_version desconhecida"),
    ('{"format_version": true, "operations": []}', "format_version desconhecida"),
    ('{"format_version": 1, "operations": {}}', "operations não é uma lista"),
])
def test_arquivo_recusado_nao_quebra_a_rodada(rodada, texto, motivo):
    rel = rodada(None, texto=texto)
    assert rel["file"]["status"] == "rejected" and rel["file"]["reason"] == motivo
    assert rel["operations"] == [] and rodada.ler() == _acao()


def test_arquivo_ausente(rodada):
    assert rodada(None)["file"]["status"] == "missing"


def test_arquivo_ilegivel(rodada):
    rodada.arquivo.write_bytes(b"\xff\xfe")
    assert rodada(None)["file"]["status"] == "rejected"


def test_arquivo_do_repositorio_e_valido():
    assert pipeline.validar(Path(__file__).resolve().parents[2] / pipeline.ARQUIVO_PADRAO) == []


# ------------------------------------------------------------------ repetição
def test_repetir_nao_muda_nada(rodada):
    """Nova raspagem ou mesma pasta: mesmo relatório e mesmas ações."""
    ops = [_op(), _op(op_id=ID_2, field="Natureza", old_value="Ensino", new_value="Pesquisa")]
    rodada(ops)
    rel, acao = rodada.relatorio.read_bytes(), rodada.ler()
    for raspar in (False, True):
        rodada(ops, raspar=raspar)
        assert rodada.relatorio.read_bytes() == rel and rodada.ler() == acao


def test_retirar_a_operacao_devolve_o_valor_do_src(rodada):
    rodada([_op()])
    rodada([], raspar=False)
    assert rodada.ler() == _acao()


# ------------------------------------------------------------------ privacidade
def test_dado_pessoal_nunca_aparece(rodada, capsys, monkeypatch):
    segredos = [CPF, "2733334444", "12345678909", "a@b.com.br", "27999998888"]
    ops = [_op(op_id=s, acao_id=s, field=s, reason=s, old_value=s) for s in segredos]
    ops += [_op(reason=s) for s in segredos] + [{s: s} for s in segredos]
    rodada(ops)
    monkeypatch.setattr(pipeline, "RELATORIO_PADRAO", rodada.relatorio)
    cli.main(["validar", "--arquivo", str(rodada.arquivo)])
    cli.main(["aplicar", "--arquivo", str(rodada.arquivo), "--acoes", str(rodada.dir / "serra"),
              "--relatorio", str(rodada.relatorio)])
    cap = capsys.readouterr()
    publicado = rodada.relatorio.read_text(encoding="utf-8") + cap.out + cap.err
    assert not [s for s in segredos if s in publicado]
    auditar_pii(publicado)


def test_valor_do_src_com_dado_pessoal_nao_vai_ao_relatorio(rodada):
    [r] = rodada([_op(field="Coordenador(a)", old_value="x", new_value="Beltrana da Silva")],
                 _acao(**{"Coordenador(a)": f"Fulana {CPF}"}))["operations"]
    assert r["outcome"] == "conflict" and r["source_value"] is None


@pytest.mark.parametrize("texto, esperado", [
    (PROC, False), ("Edital 01/2024, de 10/12/2026", False), ("biênio 2020-2024", False),
    ("Desenv. Institucional", False), ("10 11 12 de maio", False), ("R$ 1.234.567,89", False),
    ("de 2020 2024", False), ("ação 5852 de 2024", False),
    ("123 456 789 09", True), ("123-456-789-09", True), ("123.456.789/09", True), ("123.456.789 - 09", True),
    ("123.456\u200b.789-09", True), ("１２３.４５６.７８９-０９", True), ("3333-4444", True),
    ("a @ b.com", True), ("a＠b.com", True), ("a(at)ifes.edu.br", True), ("a arroba ifes.edu.br", True),
    (CPF, True), ("12345678909", True), ("fulano@ifes.edu.br", True), ("(27) 3333-4444", True),
    ("27 99999-8888", True), ("+55 27 99999-8888", True), ("99999-8888", True),
])
def test_tem_pii(texto, esperado):
    assert tem_pii(texto) is esperado


# ------------------------------------------------------------------ CLI e publicação
def test_cli_validar(rodada, capsys):
    rodada([_op()])
    assert cli.main(["validar", "--arquivo", str(rodada.arquivo)]) == 0
    rodada([_op(), _op(op_id=ID_2, field="Resumo")])
    assert cli.main(["validar", "--arquivo", str(rodada.arquivo)]) == 1
    assert "operação 2: campo não aceito" in capsys.readouterr().err
    assert cli.main(["validar", "--arquivo", str(rodada.dir / "nao-existe.json")]) == 1


@pytest.mark.parametrize("ops, marca", [([], "::notice::"), ([None], "::warning::")])
def test_cli_aplicar_nunca_falha_por_causa_do_arquivo(rodada, capsys, monkeypatch, ops, marca):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    rodada(ops)
    assert cli.main(["aplicar", "--acoes", str(rodada.dir / "serra"), "--arquivo", str(rodada.arquivo),
                     "--relatorio", str(rodada.relatorio)]) == 0
    assert capsys.readouterr().out.startswith(marca + "Curadoria: 0 aplicadas")


def test_correcao_chega_a_tudo_o_que_e_publicado(rodada):
    """Curadoria -> consolidar -> export: a API inteira sai corrigida."""
    rodada([
        _op(),
        _op(op_id=ID_2, field="Coordenador(a)", old_value="Fulana de Tal", new_value="Beltrana da Silva"),
        _op(op_id=ID_1.replace("6", "7"), field="Tipo ação", old_value="Projeto", new_value="Programa"),
    ])
    d = rodada.dir
    cons = consolidar(d / "serra", d / "part", d / "cons.json")
    exportar_api(cons, d / "serra", d / "part", d / "formandos", d / "docs")
    api = d / "docs" / "api"
    ler = lambda f: json.loads((api / f).read_text(encoding="utf-8"))  # noqa: E731
    acao = ler("acoes/108.json")
    assert (acao["Campus"], acao["Coordenador(a)"], acao["Tipo ação"]) == ("Serra", "Beltrana da Silva", "Programa")
    assert ler("busca.json")[0]["coordenador"] == ler("acoes/index.json")[0]["coordenador"] == "Beltrana da Silva"
    assert ler("painel.json")["forproex"]["programas"] == 1
    tudo = "".join(f.read_text(encoding="utf-8") for f in api.rglob("*.json"))
    assert "Fulana" not in tudo and "_curadoria" not in tudo


def test_grafia_do_coordenador_troca_a_pagina_da_pessoa(rodada):
    d, pessoas = rodada.dir, rodada.dir / "docs" / "api" / "extensionistas"
    src = _acao(**{"Coordenador(a)": "Jessika Souza"})

    def publicar(ops):
        rodada(ops, src)
        cons = consolidar(d / "serra", d / "part", d / "cons.json")
        exportar_api(cons, d / "serra", d / "part", d / "formandos", d / "docs")
        return sorted(f.stem for f in pessoas.glob("*.json") if f.stem not in ("index", "todos"))

    assert publicar([]) == ["jessika-souza"]
    assert publicar([_op(field="Coordenador(a)", old_value="Jessika Souza", new_value="Jéssica Souza")]) \
        == ["jessica-souza"]


def test_so_existe_set_field(rodada):
    [r] = rodada([_op(op="rename_person")])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", "valor inválido: op")


def test_campos_aceitos():
    assert set(CAMPOS_ACEITOS) == {"Campus", "Coordenador(a)", "Natureza", "Tipo ação",
                                   "Grande área conhecimento", "Área temática principal"}
