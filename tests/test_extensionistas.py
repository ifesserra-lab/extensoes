"""Ordem estável na API: a mesma coleta gera sempre o mesmo JSON."""

from __future__ import annotations

from src_etl.dashboard.extensionistas import coletar_extensionistas
from src_etl.dashboard.temas import payload_treemap_tema


def test_atividades_em_ordem_estavel():
    ids = [str(i) for i in range(130, 100, -1)]
    acao = {"acao_id": "1", "Título ação": "A", "Natureza": "Extensão", "Data de cadastro": "01/01/2024",
            "participacoes": [{"tipo": "Equipe", "Nome": "Fulana", "Função": "Docente", "atividade_id": i}
                              for i in ids]}
    [pessoa] = coletar_extensionistas({"acoes": [acao]})
    assert [a["atividade_id"] for a in pessoa["atividades"]] == sorted(ids)


def test_tipos_do_treemap_em_ordem_estavel():
    tipos = ["Projeto", "Evento", "Curso", "Programa", "Produto", "Prestação de Serviço", "Programa em Rede"]
    acoes = [{"acao_id": str(i), "Título ação": "A", "Natureza": "Extensão", "Tipo ação": t,
              "total_participacoes": 1} for i, t in enumerate(tipos)]
    payload = payload_treemap_tema({"acoes": acoes})
    assert list(payload["colors"]) == list(payload["labels"]) == sorted(tipos)
