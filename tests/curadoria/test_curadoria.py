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

    def rodar(ops, *acoes_src, raspar: bool = True, texto: str | None = None, pessoas=()):
        part = tmp_path / "part"
        if ops is not None or texto is not None:
            arquivo.write_text(texto if texto is not None else
                               json.dumps({"format_version": 1, "operations": ops}), encoding="utf-8")
        if raspar:
            for a in acoes_src or (_acao(),):
                (acoes / f"acao_{a['acao_id']}.json").write_text(json.dumps(a), encoding="utf-8")
            part.mkdir(exist_ok=True)
            listas = {t: [{"Nome": n, "Função": "Docente"} for tipo, n in pessoas if tipo == t]
                      for t in ("publico_alvo", "equipe_execucao")}
            (part / "participacoes_1.json").write_text(json.dumps(
                {"processo": PROC, "atividades": [{"atividade_id": "7", "atividade": "Aula", **listas}]}),
                encoding="utf-8")
        pipeline.aplicar(acoes, arquivo, rel, part)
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


# ------------------------------------------------------------------ grafia do nome
def _nome(antigo="Joao da Silva", novo="João da Silva", **kw) -> dict:
    return {"op_id": ID_1, "op": "rename_person", "old_value": antigo, "new_value": novo,
            "reason": "grafia", "author": "curador1", "created_at": "2026-12-10T12:00:00Z", **kw}


def _nomes(rodada) -> dict:
    [ativ] = json.loads((rodada.dir / "part" / "participacoes_1.json").read_text(encoding="utf-8"))["atividades"]
    return {t: [p["Nome"] for p in ativ[t]] for t in ("publico_alvo", "equipe_execucao")}


@pytest.mark.parametrize("antigo, novo", [
    ("Joao da Silva", "João da Silva"),     # só acento
    ("JOAO DA SILVA", "João da Silva"),     # caixa diferente da do SRC
    ("Joao da Silva", "Jonas da Silva"),    # outra letra
])
def test_nome_corrigido_em_todas_as_acoes(rodada, antigo, novo):
    acoes = [_acao(**{"Coordenador(a)": "Joao da Silva"}), _acao(acao_id="109", **{"Coordenador(a)": "Ana"}),
             _acao(acao_id="110", **{"Coordenador(a)": "Joao  da Silva"})]
    [r] = rodada([_nome(antigo, novo)], *acoes, pessoas=[
        ("equipe_execucao", "Joao da Silva"), ("equipe_execucao", "Ana"), ("publico_alvo", "Joao da Silva")])["operations"]
    assert (r["op"], r["outcome"], r["source_value"]) == ("rename_person", "applied", "Joao da Silva")
    assert [rodada.ler(i)["Coordenador(a)"] for i in ("108", "109", "110")] == [novo, "Ana", novo]
    assert _nomes(rodada) == {"equipe_execucao": [novo, "Ana"], "publico_alvo": [novo]}


def test_nome_de_quem_so_esta_na_equipe(rodada):
    [r] = rodada([_nome()], pessoas=[("equipe_execucao", "Joao da Silva")])["operations"]
    assert r["outcome"] == "applied" and _nomes(rodada)["equipe_execucao"] == ["João da Silva"]


def test_nome_ja_corrigido_no_src(rodada):
    [r] = rodada([_nome()], pessoas=[("equipe_execucao", "João da Silva")])["operations"]
    assert r["outcome"] == "already_matched"


def test_publico_alvo_nao_e_revelado(rodada):
    """Dizer `applied` contaria que a pessoa participou: o público-alvo não é publicado."""
    [r] = rodada([_nome()], pessoas=[("publico_alvo", "Joao da Silva")])["operations"]
    assert r["outcome"] == "missing_record" and _nomes(rodada)["publico_alvo"] == ["Joao da Silva"]


def test_duas_grafias_para_a_mesma_pessoa_vence_a_mais_recente(rodada):
    rel = rodada([_nome(novo="João Silva", created_at="2026-12-11T00:00:00Z"), _nome("JOÃO DA SILVA", "João S.", op_id=ID_2)],
                 pessoas=[("equipe_execucao", "Joao da Silva")])
    assert [(r["op_id"], r["outcome"]) for r in rel["operations"]] == [(ID_1, "applied"), (ID_2, "superseded")]
    assert _nomes(rodada)["equipe_execucao"] == ["João Silva"]


def test_correcoes_de_nome_nao_se_encadeiam(rodada):
    rodada([_nome("Ana", "Bia"), _nome("Bia", "Caio", op_id=ID_2)],
           pessoas=[("equipe_execucao", "Ana"), ("equipe_execucao", "Bia")])
    assert _nomes(rodada)["equipe_execucao"] == ["Bia", "Caio"]


def test_grafia_vale_tambem_sobre_coordenador_corrigido(rodada):
    rodada([_op(field="Coordenador(a)", old_value="Fulana de Tal", new_value="Joao da Silva"), _nome(op_id=ID_2)],
           pessoas=[("equipe_execucao", "Joao da Silva")])
    assert rodada.ler()["Coordenador(a)"] == "João da Silva"


@pytest.mark.parametrize("ruim, motivo", [
    ({"new_value": CPF}, "dado pessoal"), ({"old_value": "a@b.com.br"}, "dado pessoal"),
    ({"old_value": None}, "valor inválido: old_value"), ({"new_value": " "}, "valor inválido: new_value"),
    ({"new_value": "\u674e"}, "nome sem letras"), ({"acao_id": "108"}, "campo desconhecido na operação"),
])
def test_nome_invalido(rodada, ruim, motivo):
    [r] = rodada([_nome(**ruim)], pessoas=[("equipe_execucao", "Joao da Silva")])["operations"]
    assert (r["outcome"], r["reason"]) == ("invalid", motivo)
    assert _nomes(rodada)["equipe_execucao"] == ["Joao da Silva"]


def test_nome_repetir_nao_muda_e_retirar_desfaz(rodada):
    pessoas = [("equipe_execucao", "Joao da Silva"), ("publico_alvo", "Joao da Silva")]
    arq = rodada.dir / "part" / "participacoes_1.json"
    rodada([], pessoas=pessoas)
    original = json.loads(arq.read_text(encoding="utf-8"))
    rodada([_nome()], pessoas=pessoas)
    antes, rel = arq.read_bytes(), rodada.relatorio.read_bytes()
    rodada([_nome()], raspar=False)
    assert (arq.read_bytes(), rodada.relatorio.read_bytes()) == (antes, rel)
    rodada([], raspar=False)
    assert json.loads(arq.read_text(encoding="utf-8")) == original


def test_pessoa_com_duas_grafias_vira_uma_so_na_api(rodada):
    d, api = rodada.dir, rodada.dir / "docs" / "api"
    src = _acao(**{"Coordenador(a)": "Jessica Souza"})

    def publicar(ops):
        rodada(ops, src, pessoas=[("equipe_execucao", "Jessika Souza")])
        cons = consolidar(d / "serra", d / "part", d / "cons.json")
        exportar_api(cons, d / "serra", d / "part", d / "formandos", d / "docs")
        return sorted(f.stem for f in (api / "extensionistas").glob("*.json") if f.stem not in ("index", "todos"))

    assert publicar([]) == ["jessica-souza", "jessika-souza"]
    assert publicar([_nome("Jessika Souza", "Jéssica Souza"), _nome("Jessica Souza", "Jéssica Souza", op_id=ID_2)]) \
        == ["jessica-souza"]
    tudo = "".join(f.read_text(encoding="utf-8") for f in api.rglob("*.json"))
    assert "Jessika" not in tudo and "Jessica" not in tudo and "Jéssica Souza" in tudo


# ------------------------------------------------------------------ arquivo
@pytest.mark.parametrize("texto, motivo", [
    ("{", "JSON inválido ou ilegível"),
    ("", "JSON inválido ou ilegível"),
    ("[" * 200_000, "JSON inválido ou ilegível"),
    ("[]", "estrutura inválida"),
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
    segredos = [CPF, "12345678909", "a@b.com.br", "27999998888"]
    ops = [_op(op_id=s, acao_id=s, field=s, reason=s, old_value=s) for s in segredos]
    ops += [_op(reason=s) for s in segredos] + [{s: s} for s in segredos]
    rodada(ops)
    monkeypatch.setattr(pipeline, "RELATORIO_PADRAO", rodada.relatorio)
    cli.main(["validar", "--arquivo", str(rodada.arquivo)])
    cli.main(["aplicar", "--arquivo", str(rodada.arquivo), "--acoes", str(rodada.dir / "serra"),
              "--part", str(rodada.dir / "part"),
              "--relatorio", str(rodada.relatorio)])
    cap = capsys.readouterr()
    publicado = rodada.relatorio.read_text(encoding="utf-8") + cap.out + cap.err
    assert not [s for s in segredos if s in publicado]
    auditar_pii(publicado)


def test_valor_do_src_com_dado_pessoal_nao_vai_ao_relatorio(rodada):
    [r] = rodada([_op(field="Coordenador(a)", old_value="x", new_value="Beltrana")],
                 _acao(**{"Coordenador(a)": f"Fulana {CPF}"}))["operations"]
    assert r["outcome"] == "conflict" and r["source_value"] is None


@pytest.mark.parametrize("texto, esperado", [
    (PROC, False), ("Edital 01/2024, de 10/12/2026", False), ("biênio 2020-2024", False),
    ("Desenv. Institucional", False), ("10 11 12 de maio", False), ("R$ 1.234.567,89", False),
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
    assert cli.main(["validar", "--arquivo", str(rodada.dir / "nao-existe.json")]) == 0


@pytest.mark.parametrize("ops, marca", [([], "::notice::"), ([None], "::warning::")])
def test_cli_aplicar_nunca_falha_por_causa_do_arquivo(rodada, capsys, monkeypatch, ops, marca):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    rodada(ops)
    assert cli.main(["aplicar", "--acoes", str(rodada.dir / "serra"), "--arquivo", str(rodada.arquivo),
                     "--part", str(rodada.dir / "part"),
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


def test_campos_aceitos():
    assert set(CAMPOS_ACEITOS) == {"Campus", "Coordenador(a)", "Natureza", "Tipo ação",
                                   "Grande área conhecimento", "Área temática principal"}
