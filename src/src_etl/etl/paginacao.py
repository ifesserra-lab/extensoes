"""Paginação das tabelas do SRC (PrimeFaces)."""

from __future__ import annotations

from playwright.async_api import TimeoutError as PlaywrightTimeout

from .erros import FalhaDeColeta

ESPERA_PAGINA_MS = 45_000


async def proxima_pagina(page, tabela: str) -> bool:
    """Avança a tabela (seletor CSS) uma página; False se já estava na última.

    Espera as LINHAS mudarem, pelo índice `data-ri`. O indicador "Página: 2/21"
    não serve: quando o SRC responde com erro, ele avança e as linhas não.
    """
    botao = page.locator(f"{tabela} .ui-paginator-next").first
    if await botao.count() == 0 or "ui-state-disabled" in (await botao.get_attribute("class") or ""):
        return False
    linha = f"{tabela} tbody tr"
    antes = await page.locator(linha).first.get_attribute("data-ri")
    await botao.click()
    try:
        await page.wait_for_function(
            """([sel, antes]) => {
                const ri = document.querySelector(sel)?.getAttribute('data-ri');
                return ri != null && ri !== antes;
            }""",
            arg=[linha, antes], timeout=ESPERA_PAGINA_MS,
        )
    except PlaywrightTimeout as e:
        raise FalhaDeColeta(f"a tabela {tabela} não avançou de página") from e
    return True
