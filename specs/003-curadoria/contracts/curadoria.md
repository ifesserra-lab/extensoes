# Contrato: arquivo e relatório de curadoria

Entre o research_hub (produz o arquivo, lê o relatório) e este repositório (lê o arquivo, produz o relatório).

## 1. Arquivo: `estado/curadoria.json`

```json
{
  "format_version": 1,
  "operations": [
    {
      "op_id": "6f1c2b9e-0d3a-4c55-9a51-2f3c8e7d1a10",
      "op": "set_field",
      "acao_id": "108",
      "processo": "23158.000916/2013-02",
      "field": "Campus",
      "old_value": "Vitória",
      "new_value": "Serra",
      "reason": "texto livre",
      "author": "login do curador",
      "created_at": "2026-12-10T12:00:00Z"
    }
  ]
}
```

Todas as chaves são obrigatórias, e não há outras nem repetidas. Nenhum texto passa de 500 caracteres.

Para corrigir a grafia de um nome, use `set_field` no campo `Coordenador(a)`, com uma operação por ação.

| Chave | Regra |
|---|---|
| `op_id` | UUID, sem repetição no arquivo |
| `op` | `set_field` |
| `acao_id` | texto, só dígitos (até 7) |
| `processo` | igual ao `Processo nº` da ação |
| `field` | `Campus`, `Coordenador(a)`, `Natureza`, `Tipo ação`, `Grande área conhecimento` ou `Área temática principal` |
| `old_value` | valor no SRC quando a correção foi feita; `null` ou `""` se estava vazio. Não é a categoria `(inferida)` |
| `new_value` | um dos valores do SRC para o campo; em `Coordenador(a)`, nome e sobrenome, só com letras, espaço, `.`, `'` e `-` |
| `reason`, `author` | texto não vazio, sem CPF, e-mail ou telefone |
| `created_at` | ISO 8601 com fuso horário |

## 2. Relatório: `docs/api/curadoria_relatorio.json`

Publicado em `https://ifesserra-lab.github.io/extensoes/api/curadoria_relatorio.json`.

```json
{
  "format_version": 1,
  "file": {"status": "read", "path": "estado/curadoria.json", "reason": null, "operations": 1},
  "counts": {"applied": 1, "already_matched": 0, "conflict": 0,
             "invalid": 0, "missing_record": 0, "superseded": 0},
  "operations": [
    {"op_id": "6f1c2b9e-0d3a-4c55-9a51-2f3c8e7d1a10", "acao_id": "108", "field": "Campus",
     "outcome": "applied", "reason": null, "source_value": "Vitória"}
  ]
}
```

| `outcome` | Quando | A correção vale? |
|---|---|---|
| `applied` | o SRC traz `old_value` | sim |
| `already_matched` | o SRC já traz `new_value` | não é preciso |
| `conflict` | o SRC traz um terceiro valor, em `source_value` | sim |
| `superseded` | há correção mais recente para a mesma ação e campo | não |
| `invalid` | operação mal formada, campo ou valor não aceito, `processo` divergente, `op_id` repetido ou dado pessoal | não |
| `missing_record` | a ação não existe | não |

- `file.status`: `read`, `missing` ou `rejected` (com `file.reason`; nenhuma operação é aplicada).
- `op_id`, `acao_id` e `field` são `null` quando não têm o formato esperado.
- `source_value` é `null` quando não se aplica ou quando o valor do SRC contém dado pessoal.
