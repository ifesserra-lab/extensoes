"""Regras da curadoria: funções puras, sem I/O."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, Mapping, Optional

from pydantic import ValidationError

from .models import (
    _RE_ACAO_ID, _RE_UUID, CAMPOS_ACEITOS, MAX_TEXTO, RE_NOME, Operacao, Resultado, tem_pii,
)

# valores originais do SRC dos campos corrigidos, guardados na própria ação (só em data/)
CHAVE_ORIGINAIS = "_curadoria"


def _texto(valor: Any) -> str:
    return " ".join(unicodedata.normalize("NFC", str(valor or "")).split())


def _seguro(bruta: Any, chave: str, padrao: str) -> Optional[str]:
    """O valor da chave só se tiver o formato esperado; senão ``None`` (pode ser dado pessoal)."""
    valor = bruta.get(chave) if isinstance(bruta, dict) else None
    valor = valor.strip() if isinstance(valor, str) else ""
    return valor if re.fullmatch(padrao, valor) else None


def _identificar(bruta: Any) -> dict[str, Optional[str]]:
    campo = bruta.get("field") if isinstance(bruta, dict) else None
    return {
        "op_id": _seguro(bruta, "op_id", _RE_UUID),
        "acao_id": _seguro(bruta, "acao_id", _RE_ACAO_ID),
        "field": campo if isinstance(campo, str) and campo in CAMPOS_ACEITOS else None,
    }


def _motivo_schema(exc: ValidationError) -> str:
    """Primeiro erro do schema, sem copiar valores nem nomes de chaves desconhecidas."""
    erro = exc.errors()[0]
    if erro["type"] == "extra_forbidden":
        return "campo desconhecido na operação"
    nome = ".".join(str(x) for x in erro["loc"])
    return f"campo ausente: {nome}" if erro["type"] == "missing" else f"valor inválido: {nome}"


def validar_operacoes(brutas: list[Any]) -> list[Operacao | str]:
    """Para cada operação, o objeto validado ou o motivo da recusa (texto fixo, sem valores)."""
    repetidos = Counter(
        op_id.lower() for b in brutas if (op_id := _seguro(b, "op_id", _RE_UUID)))
    saida: list[Operacao | str] = []
    for bruta in brutas:
        if not isinstance(bruta, dict):
            saida.append("operação mal formada")
            continue
        textos = [t for t in (*bruta, *bruta.values()) if isinstance(t, str)]
        if any(len(t) > MAX_TEXTO for t in textos):
            saida.append("texto longo demais")
            continue
        # op_id e created_at têm formato próprio, conferido pelo schema
        textos = [v for k, v in bruta.items() if k not in ("op_id", "created_at") and isinstance(v, str)]
        if any(map(tem_pii, [*bruta, *textos])):
            saida.append("dado pessoal")
            continue
        try:
            op = Operacao.model_validate(bruta)
        except ValidationError as exc:
            saida.append(_motivo_schema(exc))
            continue
        if op.field not in CAMPOS_ACEITOS:
            saida.append("campo não aceito")
        elif (validos := CAMPOS_ACEITOS[op.field]) is not None and _texto(op.new_value) not in validos:
            saida.append("new_value não existe no SRC para este campo")
        elif validos is None and not RE_NOME.fullmatch(_texto(op.new_value)):
            saida.append("new_value não é um nome completo")
        elif repetidos[op.op_id.lower()] > 1:
            saida.append("op_id repetido")
        else:
            saida.append(op)
    return saida


def restaurar(acao: Mapping[str, Any]) -> dict[str, Any]:
    """A ação como veio do SRC, desfazendo uma curadoria anterior."""
    nova = dict(acao)
    for campo, valor in (nova.pop(CHAVE_ORIGINAIS, None) or {}).items():
        if valor is None:
            nova.pop(campo, None)
        else:
            nova[campo] = valor
    return nova


def corrigir(acao: Mapping[str, Any], correcoes: Mapping[str, str]) -> dict[str, Any]:
    """Aplica as correções sobre os dados do SRC. Idempotente."""
    nova = restaurar(acao)
    if not correcoes:
        return nova
    originais = {campo: nova.get(campo) for campo in correcoes}
    for campo, valor in correcoes.items():
        nova[campo] = valor
        if (inferida := f"{campo} (inferida)") in nova:  # o campo passou a ter valor: ela não vale mais
            originais[inferida] = nova.pop(inferida)
    nova[CHAVE_ORIGINAIS] = originais
    return nova


def avaliar(
    brutas: list[Any], acoes: Mapping[str, Mapping[str, Any]]
) -> tuple[list[Resultado], dict[str, dict[str, str]]]:
    """Desfecho de cada operação (na ordem do arquivo) e as correções por ação.

    ``acoes``: ``acao_id`` -> ação como veio do SRC.
    """
    resultados: list[Optional[Resultado]] = []
    vencedoras: dict[tuple[str, str], tuple[int, Operacao]] = {}
    for i, (bruta, op) in enumerate(zip(brutas, validar_operacoes(brutas))):
        ids = _identificar(bruta)
        if isinstance(op, str):
            resultados.append(Resultado(**ids, outcome="invalid", reason=op))
            continue
        ids = {"op_id": op.op_id, "acao_id": op.acao_id, "field": op.field}
        acao = acoes.get(op.acao_id)
        if acao is None:
            resultados.append(Resultado(**ids, outcome="missing_record", reason="ação não existe"))
            continue
        if _texto(acao.get("Processo nº")) != _texto(op.processo):
            resultados.append(Resultado(**ids, outcome="invalid", reason="processo divergente"))
            continue
        resultados.append(None)  # decidido abaixo: só uma operação vale por ação e campo
        chave = (op.acao_id, op.field)
        atual = vencedoras.get(chave)
        if atual is not None:
            perdedora = i if op.created_at < atual[1].created_at else atual[0]
            resultados[perdedora] = Resultado(
                **ids | {"op_id": brutas[perdedora]["op_id"].strip()},
                outcome="superseded", reason="substituída por operação mais recente")
            if perdedora == i:
                continue
        vencedoras[chave] = (i, op)

    correcoes: dict[str, dict[str, str]] = {}
    for (acao_id, campo), (i, op) in vencedoras.items():
        origem = _texto(acoes[acao_id].get(campo))
        publicavel = None if tem_pii(origem) else origem
        ids = {"op_id": op.op_id, "acao_id": acao_id, "field": campo}
        if origem == _texto(op.new_value):
            resultados[i] = Resultado(**ids, outcome="already_matched", source_value=publicavel)
            continue
        correcoes.setdefault(acao_id, {})[campo] = _texto(op.new_value)
        if origem == _texto(op.old_value):
            resultados[i] = Resultado(**ids, outcome="applied", source_value=publicavel)
        else:
            resultados[i] = Resultado(
                **ids, outcome="conflict", reason="o SRC mudou para outro valor", source_value=publicavel)
    return [r for r in resultados if r is not None], correcoes
