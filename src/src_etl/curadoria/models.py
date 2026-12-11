"""Schema das operações de curadoria, campos aceitos e trava de dados pessoais."""

from __future__ import annotations

import re
import unicodedata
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

# No máximo 7 dígitos: com mais, o acao_id poderia ser um telefone ou CPF, e ele vai para o relatório.
_RE_ACAO_ID = r"^[0-9]{1,7}$"
_RE_UUID = r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"

# Limite de qualquer texto: sem ele, um texto enorme prenderia a busca por dados pessoais.
MAX_TEXTO = 500

# Nome completo: ao menos duas palavras, só com letras, ponto, apóstrofo e hífen. Barra HTML, e também
# palavras como "CPF" e "Email", que a trava de dados pessoais do export recusaria, parando a rodada.
_LETRA = "A-Za-zÀ-ÖØ-öø-ſ"
RE_NOME = re.compile(rf"[{_LETRA}][{_LETRA}.'’-]*(?: [{_LETRA}][{_LETRA}.'’-]*)+")

_RE_PII = re.compile(
    r"(?<!\d)\d{3}[\s./–-]{0,3}\d{3}[\s./–-]{0,3}\d{3}[\s./–-]{0,3}\d{2}(?!\d)"  # CPF
    r"|[\w.%+-]+\s{0,3}(?:@|[(\[]\s?at\s?[)\]]|\barroba\b)\s{0,3}[\w-]+\.[\w.-]+"  # e-mail
    r"|(?<!\d)(?!(?:19|20)\d\d\D(?:19|20)\d\d)[2-5]\d{3}[\s.-]\d{4}(?!\d)"  # fixo sem DDD (2020-2024 não é)
    r"|(?<!\d)(?:55[\s.-]?)?\(?\d{2}\)?[\s.-]{0,2}9?[\s.-]?\d{4}[\s.-]?\d{4}(?!\d)"  # telefone c/ DDD
    r"|(?<!\d)9\d{4}[\s.-]?\d{4}(?!\d)"                                       # celular sem DDD
)


def tem_pii(texto: str) -> bool:
    """``True`` se o texto contiver CPF, e-mail ou telefone."""
    # formas alternativas dos mesmos caracteres (１２３) e caracteres invisíveis no meio do número
    texto = "".join(c for c in unicodedata.normalize("NFKC", texto) if unicodedata.category(c) != "Cf")
    return bool(_RE_PII.search(texto))


class Operacao(BaseModel):
    """Uma correção: ``field`` da ação ``acao_id`` passa a valer ``new_value``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    op_id: str = Field(pattern=_RE_UUID)
    op: Literal["set_field"]
    acao_id: str = Field(pattern=_RE_ACAO_ID)
    processo: str = Field(min_length=1)
    field: str = Field(min_length=1)
    old_value: Optional[str]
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
    acao_id: Optional[str]
    field: Optional[str]
    outcome: Desfecho
    reason: Optional[str] = None
    source_value: Optional[str] = None
