# Feature Specification: Curadoria do research_hub reaplicada a cada rodada

**Feature Branch**: `feat/curadoria`

**Created**: 2026-12-10

**Status**: Implementada

**Input**: issue #10

## Contexto

A atualização semanal raspa o SRC do zero, então toda correção feita no research_hub se perdia na rodada
seguinte. As correções passam a ficar em `estado/curadoria.json`, versionado e alterado só por Pull Request,
e são reaplicadas a cada rodada **com prioridade sobre o SRC**. O formato está em
[contracts/curadoria.md](contracts/curadoria.md).

## Decisões

- **Campos aceitos nesta versão**: `Campus`, `Coordenador(a)`, `Natureza`, `Tipo ação`,
  `Grande área conhecimento` e `Área temática principal`. Os demais são recusados.
- **Grafia de nomes**: é a correção mais comum, e a maioria das pessoas só aparece na equipe de execução, que não
  é campo da ação. Por isso há a operação `rename_person`: corrige a pessoa em todas as ações de uma vez. A
  identidade é a mesma do site: o nome sem acentos nem maiúsculas.
- **Valores fechados**: exceto `Coordenador(a)`, só valem os valores que existem no SRC. Um valor novo no SRC
  exige atualizar `src_etl/curadoria/models.py`.
- **Quando aplica**: depois das categorias e das participações, e **antes** de consolidar. A issue pedia depois;
  antes, uma única correção por ação chega ao consolidado e aos agregados que leem as ações diretamente.
- **Duas correções para a mesma ação e campo**: vale a de `created_at` mais recente (no empate, a última do
  arquivo); a outra sai como `superseded`, desfecho acrescentado à lista da issue, como no horizon_etl.
- **Relatório sem data**: o mesmo arquivo gera sempre o mesmo `curadoria_relatorio.json`.
- **Valor original**: fica em `_curadoria`, dentro da ação em `data/` (nunca publicado), para reaplicar na mesma
  pasta sem alterar o desfecho e para desfazer uma correção retirada do arquivo.

## Requisitos

- **FR-001**: a correção aparece em toda a API publicada na rodada seguinte e nas posteriores.
- **FR-002**: toda operação do arquivo aparece no relatório uma vez, na ordem, com um único desfecho.
- **FR-003**: arquivo ausente ou inválido e operação inválida nunca interrompem a rodada.
- **FR-004**: operação com CPF, e-mail ou telefone é recusada, e o valor não é copiado para log nem relatório.
- **FR-005**: `src-etl-curadoria validar` roda no CI dos Pull Requests e falha se houver problema no arquivo.
- **FR-006**: um nome corrigido vale para a coordenação e a equipe de todas as ações, e a página com a grafia antiga
  deixa de ser publicada.
- **FR-007**: o relatório nunca revela quem está no público-alvo.

## Limitações

- Corrigir `Campus` não tira a ação do painel: ela continua entre as ações raspadas do campus Serra.
- Corrigir `Coordenador(a)` troca o coordenador da ação e não mexe na equipe. Para grafia, use `rename_person`.
- `rename_person` junta as duas pessoas se `new_value` já for o nome de outra. O mantenedor confere no PR.
- Os `.odt` de `docs/relatorios-odt` não são gerados na rodada e ficam com o nome antigo até serem refeitos.
- `validar` não sabe se a ação existe nem se o `processo` confere: isso só aparece no relatório da rodada.
- O repositório é público: o arquivo fica no histórico do git. Um dado pessoal num PR já foi publicado, mesmo
  que o CI o recuse.
