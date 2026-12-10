"""Bordas de I/O da curadoria: ler o arquivo, corrigir as ações e publicar o relatório."""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from ..categorias.load import escrever_atomico
from . import transform
from .models import DESFECHOS, VERSAO, Resultado

log = logging.getLogger("src_etl.curadoria")

ACOES_PADRAO = Path("data/serra")
PARTICIPACOES_PADRAO = Path("data/participacoes")
ARQUIVO_PADRAO = Path("estado/curadoria.json")
RELATORIO_PADRAO = Path("docs/api/curadoria_relatorio.json")


@dataclass(frozen=True)
class ArquivoLido:
    """Arquivo de curadoria: lido, ausente ou recusado inteiro (com o motivo)."""

    status: Literal["read", "missing", "rejected"]
    reason: Optional[str] = None
    operacoes: list[Any] = field(default_factory=list)


def ler_arquivo(caminho: Path | str) -> ArquivoLido:
    """Lê o arquivo de curadoria; nunca levanta."""
    p = Path(caminho)
    if not p.exists():
        return ArquivoLido("missing")
    try:
        dados = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return ArquivoLido("rejected", "JSON inválido ou ilegível")
    if not isinstance(dados, dict) or set(dados) != {"format_version", "operations"}:
        return ArquivoLido("rejected", "estrutura inválida")
    if type(dados["format_version"]) is not int or dados["format_version"] != VERSAO:
        return ArquivoLido("rejected", "format_version desconhecida")
    if not isinstance(dados["operations"], list):
        return ArquivoLido("rejected", "operations não é uma lista")
    return ArquivoLido("read", operacoes=dados["operations"])


def montar_relatorio(arquivo: Path | str, lido: ArquivoLido, resultados: list[Resultado]) -> dict[str, Any]:
    """Relatório publicado. Sem data, para o mesmo arquivo gerar sempre o mesmo JSON."""
    contagem = Counter(r.outcome for r in resultados)
    return {
        "format_version": VERSAO,
        "file": {"status": lido.status, "path": Path(arquivo).as_posix(), "reason": lido.reason,
                 "operations": len(lido.operacoes)},
        "counts": {d: contagem[d] for d in DESFECHOS},
        "operations": [asdict(r) for r in resultados],
    }


def _ler_jsons(pasta: Path | str, padrao: str) -> dict[Path, dict[str, Any]]:
    return {p: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(pasta).glob(padrao))}


def _corrigir_nomes(participacao: dict[str, Any], nomes: dict[str, str]) -> dict[str, Any]:
    """Corrige os nomes nas atividades; no público-alvo também, para a pessoa não virar duas."""
    def corrigir(pessoa: dict[str, Any]) -> dict[str, Any]:
        novo = transform.trocar_nome(transform.restaurar(pessoa).get("Nome"), nomes)
        return transform.corrigir(pessoa, {"Nome": novo} if novo else {})

    return {**participacao, "atividades": [
        {**ativ, **{k: [corrigir(x) for x in ativ[k]] for k in ("publico_alvo", "equipe_execucao") if k in ativ}}
        for ativ in participacao.get("atividades", [])]}


def aplicar(
    acoes_dir: Path | str = ACOES_PADRAO,
    arquivo: Path | str = ARQUIVO_PADRAO,
    relatorio_path: Path | str = RELATORIO_PADRAO,
    part_dir: Path | str = PARTICIPACOES_PADRAO,
) -> dict[str, Any]:
    """Corrige as ações e as participações e publica o relatório, que também é devolvido.

    Problema no arquivo de curadoria nunca interrompe a rodada: vira resultado no relatório.
    """
    lido = ler_arquivo(arquivo)
    caminhos = _ler_jsons(acoes_dir, "acao_*.json")
    participacoes = _ler_jsons(part_dir, "participacoes_*.json")
    if not caminhos:
        log.warning("nenhuma ação em %s", acoes_dir)
    do_src = {str(d.get("acao_id")): transform.restaurar(d) for d in caminhos.values()}
    equipe = [transform.restaurar(pessoa).get("Nome") or ""
              for d in participacoes.values() for ativ in d.get("atividades", [])
              for pessoa in ativ.get("equipe_execucao", [])]
    resultados, correcoes, nomes = transform.avaliar(lido.operacoes, do_src, equipe)
    for p, dados in caminhos.items():
        nova = transform.corrigir(dados, correcoes.get(str(dados.get("acao_id")), {}))
        if nova != dados:
            escrever_atomico(p, json.dumps(nova, ensure_ascii=False, indent=2))
    for p, dados in participacoes.items():
        nova = _corrigir_nomes(dados, nomes)
        if nova != dados:
            escrever_atomico(p, json.dumps(nova, ensure_ascii=False, indent=2))
    relatorio = montar_relatorio(arquivo, lido, resultados)
    escrever_atomico(relatorio_path, json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n")
    return relatorio


def validar(arquivo: Path | str = ARQUIVO_PADRAO) -> list[str]:
    """Problemas do arquivo, sem copiar valores; lista vazia se estiver tudo certo."""
    lido = ler_arquivo(arquivo)
    if lido.status == "rejected":
        return [f"arquivo recusado: {lido.reason}"]
    return [f"operação {i}: {op}"
            for i, op in enumerate(transform.validar_operacoes(lido.operacoes), 1) if isinstance(op, str)]
