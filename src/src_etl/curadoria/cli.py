"""CLI da curadoria.

Exemplos:
    src-etl-curadoria validar                     # usado no CI dos Pull Requests
    src-etl-curadoria aplicar                     # usado na atualização semanal
"""

from __future__ import annotations

import argparse
import os
import sys

from . import pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="src-etl-curadoria",
        description="Correções versionadas das ações, com prioridade sobre o SRC.")
    sub = parser.add_subparsers(dest="comando", required=True)
    p_aplicar = sub.add_parser("aplicar", help="Corrige as ações e publica o relatório")
    p_aplicar.add_argument("--acoes", default=str(pipeline.ACOES_PADRAO))
    p_aplicar.add_argument("--part", default=str(pipeline.PARTICIPACOES_PADRAO))
    p_aplicar.add_argument("--relatorio", default=str(pipeline.RELATORIO_PADRAO))
    p_validar = sub.add_parser("validar", help="Confere o arquivo; sai com 1 se houver problema")
    for p in (p_aplicar, p_validar):
        p.add_argument("--arquivo", default=str(pipeline.ARQUIVO_PADRAO))
    args = parser.parse_args(argv)

    if args.comando == "validar":
        problemas = pipeline.validar(args.arquivo)
        for problema in problemas:
            print(f"curadoria inválida: {problema}", file=sys.stderr)
        if not problemas:
            print(f"curadoria válida: {args.arquivo}")
        return 1 if problemas else 0

    rel = pipeline.aplicar(args.acoes, args.arquivo, args.relatorio, args.part)
    n = rel["counts"]
    resumo = (f"Curadoria: {n['applied']} aplicadas, {n['already_matched']} já iguais, "
              f"{n['conflict']} conflitos, {n['invalid']} inválidas, "
              f"{n['missing_record']} sem registro, {n['superseded']} substituídas.")
    if rel["file"]["status"] == "rejected":
        resumo = f"Curadoria não aplicada: {rel['file']['reason']}."
    no_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    atencao = rel["file"]["status"] == "rejected" or n["invalid"] or n["conflict"] or n["missing_record"]
    print((f"::{'warning' if atencao else 'notice'}::" if no_actions else "") + resumo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
