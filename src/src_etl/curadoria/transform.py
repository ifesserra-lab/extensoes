"""Regras da curadoria: funções puras, sem I/O."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable, Mapping, Optional

from pydantic import ValidationError

from ..dashboard.extensionistas import _norm  # a mesma identidade de pessoa usada no site
from .models import (
    _RE_ACAO_ID, _RE_UUID, CAMPOS_ACEITOS, CorrecaoCampo, CorrecaoNome, Desfecho, Operacao, Resultado,
    tem_pii,
)

# valores originais do SRC dos campos corrigidos, guardados na própria ação (só em data/)
CHAVE_ORIGINAIS = "_curadoria"


def _texto(valor: Any) -> str:
    return " ".join(str(valor or "").split())


def _seguro(bruta: Any, chave: str, padrao: str) -> Optional[str]:
    """O valor da chave só se tiver o formato esperado; senão ``None`` (pode ser dado pessoal)."""
    valor = bruta.get(chave) if isinstance(bruta, dict) else None
    valor = valor.strip() if isinstance(valor, str) else ""
    return valor if re.fullmatch(padrao, valor) else None


def _identificar(bruta: Any) -> dict[str, Optional[str]]:
    campo = bruta.get("field") if isinstance(bruta, dict) else None
    return {
        "op_id": _seguro(bruta, "op_id", _RE_UUID),
        "op": _seguro(bruta, "op", "set_field|rename_person"),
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
        # op_id e created_at têm formato próprio, conferido pelo schema
        textos = [v for k, v in bruta.items() if k not in ("op_id", "created_at") and isinstance(v, str)]
        if any(map(tem_pii, [*bruta, *textos])):
            saida.append("dado pessoal")
            continue
        try:
            modelo = CorrecaoNome if bruta.get("op") == "rename_person" else CorrecaoCampo
            op = modelo.model_validate(bruta)
        except ValidationError as exc:
            saida.append(_motivo_schema(exc))
            continue
        campo = op.field if isinstance(op, CorrecaoCampo) else None
        if campo is not None and campo not in CAMPOS_ACEITOS:
            saida.append("campo não aceito")
        elif campo and (validos := CAMPOS_ACEITOS[campo]) is not None and op.new_value not in validos:
            saida.append("new_value não existe no SRC para este campo")
        elif campo is None and not (_norm(op.old_value) and _norm(op.new_value)):
            saida.append("nome sem letras")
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
    """Aplica as correções sobre os dados do SRC (de uma ação ou de uma participação). Idempotente."""
    nova = restaurar(acao)
    if not correcoes:
        return nova
    originais = {campo: nova.get(campo) for campo in correcoes}
    for campo, valor in correcoes.items():
        nova[campo] = valor
        nova.pop(f"{campo} (inferida)", None)  # o campo passou a ter valor: a inferência não vale mais
    nova[CHAVE_ORIGINAIS] = originais
    return nova


def trocar_nome(nome: Any, nomes: Mapping[str, str]) -> Optional[str]:
    """O nome corrigido, ou ``None`` se não há o que corrigir. ``nomes``: nome normalizado -> grafia certa."""
    novo = nomes.get(_norm(nome))
    return novo if novo is not None and novo != _texto(nome) else None


def _avaliar_campo(op: CorrecaoCampo, acao: Mapping[str, Any]) -> Resultado:
    origem = _texto(acao.get(op.field))
    if origem == _texto(op.new_value):
        desfecho, motivo = "already_matched", None
    elif origem == _texto(op.old_value):
        desfecho, motivo = "applied", None
    else:
        desfecho, motivo = "conflict", "o SRC mudou para outro valor"
    return _resultado(op, desfecho, motivo, origem)


def _avaliar_nome(op: CorrecaoNome, grafias: Mapping[str, set[str]]) -> Resultado:
    antigo, novo = _norm(op.old_value), _texto(op.new_value)
    erradas = sorted(grafias.get(antigo, set()) - {novo})
    if erradas:
        return _resultado(op, "applied", None, erradas[0])
    if _norm(novo) in grafias:
        return _resultado(op, "already_matched", None, novo)
    return _resultado(op, "missing_record", "pessoa não encontrada")


def _resultado(op: Operacao, desfecho: Desfecho, motivo: Optional[str], origem: Optional[str] = None) -> Resultado:
    return Resultado(
        op_id=op.op_id, op=op.op, acao_id=getattr(op, "acao_id", None), field=getattr(op, "field", None),
        outcome=desfecho, reason=motivo,
        source_value=None if origem is None or tem_pii(origem) else origem)


def avaliar(
    brutas: list[Any], acoes: Mapping[str, Mapping[str, Any]], equipe: Iterable[str] = (),
) -> tuple[list[Resultado], dict[str, dict[str, str]], dict[str, str]]:
    """Desfecho de cada operação (na ordem do arquivo), correções por ação e correções de nome.

    ``acoes``: ``acao_id`` -> ação como veio do SRC. ``equipe``: nomes das equipes de execução.
    O público-alvo fica de fora: um desfecho sobre ele revelaria quem participou.
    """
    grafias: dict[str, set[str]] = {}
    for nome in [*(a.get("Coordenador(a)") for a in acoes.values()), *equipe]:
        if _norm(nome):
            grafias.setdefault(_norm(nome), set()).add(_texto(nome))

    resultados: dict[int, Resultado] = {}
    vencedoras: dict[tuple[str, str], tuple[int, Operacao]] = {}  # uma por ação e campo, ou por pessoa
    for i, (bruta, op) in enumerate(zip(brutas, validar_operacoes(brutas))):
        if isinstance(op, str):
            resultados[i] = Resultado(**_identificar(bruta), outcome="invalid", reason=op)
            continue
        if isinstance(op, CorrecaoNome):
            chave = ("", _norm(op.old_value))
        else:
            chave = (op.acao_id, op.field)
            acao = acoes.get(op.acao_id)
            if acao is None:
                resultados[i] = _resultado(op, "missing_record", "ação não existe")
                continue
            if _texto(acao.get("Processo nº")) != _texto(op.processo):
                resultados[i] = _resultado(op, "invalid", "processo divergente")
                continue
        vence, perde = (i, op), vencedoras.get(chave)
        if perde is not None:
            if op.created_at < perde[1].created_at:
                vence, perde = perde, vence
            resultados[perde[0]] = _resultado(
                perde[1], "superseded", "substituída por operação mais recente")
        vencedoras[chave] = vence

    correcoes: dict[str, dict[str, str]] = {}
    nomes: dict[str, str] = {}
    for i, op in vencedoras.values():
        if isinstance(op, CorrecaoNome):
            resultados[i] = _avaliar_nome(op, grafias)
            if resultados[i].outcome == "applied":
                nomes[_norm(op.old_value)] = _texto(op.new_value)
        else:
            resultados[i] = _avaliar_campo(op, acoes[op.acao_id])
            if resultados[i].outcome != "already_matched":
                correcoes.setdefault(op.acao_id, {})[op.field] = _texto(op.new_value)
    # a grafia certa vale em todas as ações, inclusive sobre um coordenador já corrigido
    for acao_id, acao in acoes.items():
        atual = correcoes.get(acao_id, {}).get("Coordenador(a)", acao.get("Coordenador(a)"))
        if (novo := trocar_nome(atual, nomes)) is not None:
            correcoes.setdefault(acao_id, {})["Coordenador(a)"] = novo
    return [resultados[i] for i in sorted(resultados)], correcoes, nomes
