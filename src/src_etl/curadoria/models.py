"""Schema das operações de curadoria, campos aceitos e trava de dados pessoais."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from ..categorias.models import AREAS_TEMATICAS, GRANDES_AREAS

VERSAO = 1

# Valores dos dropdowns da consulta pública do SRC (lidos em 2026-12-10).
_CAMPI = [
    "Alegre", "Aracruz", "Barra de São Francisco", "Cachoeiro de Itapemirim", "Cariacica",
    "Centro-Serrano", "Cefor", "Colatina", "Guarapari", "Ibatiba", "Itapina", "Linhares",
    "Montanha", "Nova Venécia", "Piúma", "Reitoria", "Santa Teresa", "São Mateus", "Serra",
    "Venda Nova do Imigrante", "Vila Velha", "Vitória", "Viana", "Presidente Kennedy",
    "Polo de Inovação Vitória",
]
_NATUREZAS = ["Ensino", "Pesquisa", "Pós-Graduação", "Extensão", "Desenv. Institucional"]
_TIPOS = [
    "Programa", "Projeto", "Curso", "Evento", "Prestação de Serviço", "Produto", "Programa em Rede",
]

# campo aceito -> valores válidos (None = texto livre)
CAMPOS_ACEITOS: dict[str, Optional[frozenset[str]]] = {
    "Campus": frozenset(_CAMPI),
    "Coordenador(a)": None,
    "Natureza": frozenset(_NATUREZAS),
    "Tipo ação": frozenset(_TIPOS),
    "Grande área conhecimento": frozenset(GRANDES_AREAS),
    "Área temática principal": frozenset(AREAS_TEMATICAS),
}

# No máximo 10 dígitos no acao_id: com 11, ele poderia ser um CPF, e o id vai para o relatório.
_RE_ACAO_ID = r"^[0-9]{1,10}$"
_RE_UUID = r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"

_RE_PII = re.compile(
    r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}[-.\s]?\d{2}(?!\d)"                          # CPF
    r"|[\w.%+-]+@[\w-]+\.[\w.-]+"                                             # e-mail
    r"|(?<!\d)(?:55[\s.-]?)?\(?\d{2}\)?[\s.-]{0,2}9?[\s.-]?\d{4}[\s.-]?\d{4}(?!\d)"  # telefone c/ DDD
    r"|(?<!\d)9\d{4}[\s.-]?\d{4}(?!\d)"                                       # celular sem DDD
)


def tem_pii(texto: str) -> bool:
    """``True`` se o texto contiver CPF, e-mail ou telefone."""
    return bool(_RE_PII.search(texto))


class _Base(BaseModel):
    """O que toda operação tem."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    op_id: str = Field(pattern=_RE_UUID)
    new_value: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1)
    author: str = Field(min_length=1)
    created_at: AwareDatetime

    @field_validator("created_at", mode="before")
    @classmethod
    def _data_em_texto(cls, v: Any) -> Any:
        if not isinstance(v, str):  # sem isto, o pydantic aceitaria um número como época Unix
            raise ValueError("created_at deve ser texto ISO 8601")
        return v


class CorrecaoCampo(_Base):
    """``field`` da ação ``acao_id`` passa a valer ``new_value``."""

    op: Literal["set_field"]
    acao_id: str = Field(pattern=_RE_ACAO_ID)
    processo: str = Field(min_length=1)
    field: str = Field(min_length=1)
    old_value: Optional[str]


class CorrecaoNome(_Base):
    """A pessoa ``old_value`` passa a se chamar ``new_value`` em todas as ações."""

    op: Literal["rename_person"]
    old_value: str = Field(min_length=1)


Operacao = CorrecaoCampo | CorrecaoNome


Desfecho = Literal[
    "applied", "already_matched", "conflict", "invalid", "missing_record", "superseded",
]
DESFECHOS: tuple[Desfecho, ...] = (
    "applied", "already_matched", "conflict", "invalid", "missing_record", "superseded",
)


@dataclass(frozen=True)
class Resultado:
    """Desfecho de uma operação. Só guarda valores seguros para publicar."""

    op_id: Optional[str]
    op: Optional[str]
    acao_id: Optional[str]
    field: Optional[str]
    outcome: Desfecho
    reason: Optional[str] = None
    source_value: Optional[str] = None
