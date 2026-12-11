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
ARQUIVO_PADRAO = Path("estado/curadoria.json")
RELATORIO_PADRAO = Path("docs/api/curadoria_relatorio.json")


@dataclass(frozen=True)
class ArquivoLido:
    """Arquivo de curadoria: lido, ausente ou recusado inteiro (com o motivo)."""

    status: Literal["read", "missing", "rejected"]
    reason: Optional[str] = None
    operacoes: list[Any] = field(default_factory=list)


class _ChaveRepetida(ValueError):
    pass


def _sem_repeticao(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    """O JSON fica só com a última chave repetida: o valor da primeira passaria sem ser conferido."""
    dados = dict(pares)
    if len(dados) != len(pares):
        raise _ChaveRepetida
    return dados


def ler_arquivo(caminho: Path | str) -> ArquivoLido:
    """Lê o arquivo de curadoria; nunca levanta."""
    p = Path(caminho)
    if not p.exists():
        return ArquivoLido("missing")
    try:
        dados = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=_sem_repeticao)
    except _ChaveRepetida:
        return ArquivoLido("rejected", "chave repetida")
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


def aplicar(
    acoes_dir: Path | str = ACOES_PADRAO,
    arquivo: Path | str = ARQUIVO_PADRAO,
    relatorio_path: Path | str = RELATORIO_PADRAO,
) -> dict[str, Any]:
    """Corrige as ações em ``acoes_dir`` e publica o relatório, que também é devolvido.

    Problema no arquivo de curadoria nunca interrompe a rodada: vira resultado no relatório.
    """
    lido = ler_arquivo(arquivo)
    caminhos: dict[Path, dict[str, Any]] = {
        p: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(acoes_dir).glob("acao_*.json"))}
    if not caminhos:
        log.warning("nenhuma ação em %s", acoes_dir)
    do_src = {str(d.get("acao_id")): transform.restaurar(d) for d in caminhos.values()}
    resultados, correcoes = transform.avaliar(lido.operacoes, do_src)
    for p, dados in caminhos.items():
        nova = transform.corrigir(dados, correcoes.get(str(dados.get("acao_id")), {}))
        if nova != dados:
            escrever_atomico(p, json.dumps(nova, ensure_ascii=False, indent=2))
    relatorio = montar_relatorio(arquivo, lido, resultados)
    escrever_atomico(relatorio_path, json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n")
    return relatorio


def validar(arquivo: Path | str = ARQUIVO_PADRAO) -> list[str]:
    """Problemas do arquivo, sem copiar valores; lista vazia se estiver tudo certo."""
    lido = ler_arquivo(arquivo)
    if lido.status == "missing":  # apagado num PR, as correções deixariam de valer sem ninguém notar
        return ["arquivo ausente"]
    if lido.status == "rejected":
        return [f"arquivo recusado: {lido.reason}"]
    return [f"operação {i}: {op}"
            for i, op in enumerate(transform.validar_operacoes(lido.operacoes), 1) if isinstance(op, str)]
