"""Fluxo autenticado: Gerenciar > Ações > pesquisa por processo.

Para cada atividade da ação coleta:
  - Público-Alvo   (alunos atendidos)   -> gerenciar-publico-alvo.xhtml?atividade=<id>
  - Equipe Execução (equipe executora)  -> gerenciar-equipe-execucao.xhtml?atividade=<id>

Exige login. As credenciais vêm de `.env` (USER/PASSWORD) ou, se ausentes, do
Infisical em runtime — nunca persistidas. O site mantém UMA sessão por usuário,
então o fluxo é sequencial e reusa a mesma sessão.

ATENÇÃO: coleta dados pessoais (nome, CPF, e-mail). Mantenha o resultado local;
`data/` já está no .gitignore.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..credentials import CredentialsError, resolve_credentials
from .models import AcaoParticipacoes, AtividadeParticipacoes

LOGIN_URL = "https://src.ifes.edu.br/src"
GER_ACAO = "https://src.ifes.edu.br/src/pages/gerenciar/gerenciar-acao.xhtml"
PUBLICO = "https://src.ifes.edu.br/src/pages/gerenciar/gerenciar-publico-alvo.xhtml?atividade="
EQUIPE = "https://src.ifes.edu.br/src/pages/gerenciar/gerenciar-equipe-execucao.xhtml?atividade="
_TBL = "frmMain:dtblParticipacoes"
ESPERA_PAGINA_MS = 30_000


class FalhaDeColeta(RuntimeError):
    """O SRC não devolveu os dados (diferente de devolver uma lista vazia)."""


class ColetaIncompleta(RuntimeError):
    """Processos que falharam mesmo após as novas tentativas."""

    def __init__(self, faltantes: list[str]) -> None:
        self.faltantes = faltantes
        super().__init__(f"{len(faltantes)} processo(s) sem coleta: {', '.join(faltantes)}")


# ------------------------------------------------------------------ credenciais
def carregar_credenciais(env_path: str | Path = ".env") -> tuple[str, str]:
    """Obtém ``USER``/``PASSWORD`` do SRC para a coleta autenticada.

    Ordem de resolução (nunca grava os valores em disco):

    1. ``USER``/``PASSWORD`` do arquivo ``.env`` — com fallback a ``SRC_USER``/
       ``SRC_PASS`` do ambiente. O arquivo tem precedência: no SO, ``USER`` já é
       uma variável de ambiente (nome do usuário do sistema) e sombrearia o valor.
    2. Se algum estiver ausente, busca ``src-user``/``src-password`` no Infisical
       em runtime (Machine Identity / Universal Auth), apenas em memória.

    Valores entre aspas no ``.env`` são interpretados: aspas simples são quase
    literais (``#`` preservado); aspas duplas processam ``\\n``/``\\"``/``\\\\``.
    """
    try:
        credenciais = resolve_credentials(env_path)
    except CredentialsError as exc:
        raise RuntimeError(str(exc)) from exc
    return credenciais.user, credenciais.password


# ------------------------------------------------------------------ navegação
async def _logado(page: Page) -> bool:
    """True se autenticado (não está na tela de login)."""
    return await page.eval_on_selector_all("input[placeholder='Senha']", "e=>e.length") == 0


async def _login(page: Page, user: str, senha: str) -> None:
    for _ in range(3):
        await page.goto(LOGIN_URL, wait_until="networkidle")
        if await _logado(page):  # sessão ainda válida
            return
        await page.fill("input[placeholder='Usuário']", user)
        await page.fill("input[placeholder='Senha']", senha)
        await page.click("button:has-text('Entrar')")
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(1500)
        if await _logado(page):
            return
    raise RuntimeError("falha no login (verifique USER/PASSWORD)")


async def _abrir_processo(page: Page, processo: str) -> None:
    """Abre a busca já filtrada pelo processo (a tabela vem pronta do servidor).

    Não usa o formulário: antes de a busca responder, a tabela dele já mostra
    "Nenhum registro encontrado", o que fazia uma resposta lenta ser lida como
    "ação sem atividades".
    """
    resp = await page.goto(f"{GER_ACAO}?num_processo={quote(processo, safe='')}",
                           wait_until="networkidle")
    if resp is None or not resp.ok:
        raise FalhaDeColeta(f"o SRC respondeu {resp.status if resp else 'nada'} à busca")
    if parse_qs(urlsplit(page.url).query).get("num_processo") != [processo]:
        raise FalhaDeColeta(f"a busca caiu em {urlsplit(page.url).path.split(';')[0]} (sessão?)")
    if await page.locator("[id$='dtblAtividades']").count() == 0:
        raise FalhaDeColeta("a página da busca veio sem a tabela de atividades")


async def _coletar_metas(page: Page) -> list[dict[str, str]]:
    """Percorre TODAS as páginas do dtblAtividades e extrai atividade_id do onclick.

    O id fica no onclick do botão Público-Alvo (window.open ...?atividade=<id>),
    então dá para coletar todas as atividades sem clicar/navegar."""
    metas: list[dict[str, str]] = []
    seen: set[str] = set()
    while True:
        rows = await page.evaluate(
            r"""() => [...document.querySelectorAll("[id$='dtblAtividades'] tbody tr")].map(tr => {
                const c=[...tr.querySelectorAll('td')].map(td=>td.innerText.trim());
                const pa=tr.querySelector("button[title='Público-Alvo']");
                const oc = pa ? (pa.getAttribute('onclick')||'') : '';
                const m = oc.match(/atividade=(\d+)/);
                return {num:c[0]||'', tipo:c[1]||'', atividade:c[2]||'', atividade_id: m?m[1]:null};
            }).filter(r => r.num && r.num.toLowerCase().indexOf('nenhum')<0)"""
        )
        for r in rows:
            if r["atividade_id"] and r["atividade_id"] not in seen:
                seen.add(r["atividade_id"])
                metas.append(r)

        nxt = page.locator("[id$='dtblAtividades'] .ui-paginator-next").first
        if await nxt.count() == 0:
            break
        cls = await nxt.get_attribute("class") or ""
        if "ui-state-disabled" in cls:
            break
        atual = await page.locator("[id$='dtblAtividades'] .ui-paginator-current").first.text_content()
        await nxt.click()
        try:
            await page.wait_for_function(
                """(prev) => {
                    const e = document.querySelector("[id$='dtblAtividades'] .ui-paginator-current");
                    return e && e.textContent.trim() !== prev;
                }""",
                arg=(atual or "").strip(), timeout=ESPERA_PAGINA_MS,
            )
        except PlaywrightTimeout as e:
            raise FalhaDeColeta("a lista de atividades não avançou de página") from e
    return metas


async def _scrape_participacoes(page: Page) -> list[dict[str, str]]:
    """Lê a tabela dtblParticipacoes em TODAS as páginas -> lista de dicts."""
    await page.wait_for_selector(f"[id='{_TBL}']", timeout=15000)
    headers = await page.eval_on_selector_all(
        f"[id='{_TBL}'] thead th", "els=>els.map(e=>e.innerText.trim())"
    )
    manter = [i for i, h in enumerate(headers) if h and h.lower() != "operação"]

    linhas: list[dict[str, str]] = []
    while True:
        rows = await page.evaluate(
            f"""() => [...document.querySelectorAll("[id='{_TBL}'] tbody tr")]
                    .map(tr => [...tr.querySelectorAll('td')].map(td=>td.innerText.trim()))"""
        )
        for r in rows:
            if len(r) <= 1 or (r and "nenhum" in r[0].lower()):
                continue
            linhas.append({headers[i]: (r[i] if i < len(r) else "") for i in manter})

        nxt = page.locator(f"[id='{_TBL}'] .ui-paginator-next").first
        if await nxt.count() == 0:
            break
        cls = await nxt.get_attribute("class") or ""
        if "ui-state-disabled" in cls:
            break
        # clica próxima e espera o indicador de página mudar (em vez de sleep fixo)
        atual = await page.locator(f"[id='{_TBL}'] .ui-paginator-current").first.text_content()
        await nxt.click()
        try:
            await page.wait_for_function(
                """([sel, prev]) => {
                    const e = document.querySelector(sel + ' .ui-paginator-current');
                    return e && e.textContent.trim() !== prev;
                }""",
                arg=[f"[id='{_TBL}']", (atual or "").strip()],
                timeout=ESPERA_PAGINA_MS,
            )
        except PlaywrightTimeout as e:
            raise FalhaDeColeta("a lista de participações não avançou de página") from e
    return linhas


async def _coletar_processo(page: Page, processo: str, log) -> AcaoParticipacoes:
    """Coleta público-alvo + equipe de todas as atividades de um processo."""
    await _abrir_processo(page, processo)
    metas = await _coletar_metas(page)  # todas as páginas do dtblAtividades
    log(f"[{processo}] {len(metas)} atividades")

    ativs: list[AtividadeParticipacoes] = []
    for meta in metas:
        atividade_id = meta["atividade_id"]
        # público-alvo e equipe por deep-link (id já extraído do onclick)
        await page.goto(PUBLICO + quote(atividade_id, safe=""), wait_until="networkidle")
        publico = await _scrape_participacoes(page)
        await page.goto(EQUIPE + quote(atividade_id, safe=""), wait_until="networkidle")
        equipe = await _scrape_participacoes(page)

        ativs.append(AtividadeParticipacoes(
            num=meta["num"], atividade=meta["atividade"], tipo=meta["tipo"],
            atividade_id=atividade_id, publico_alvo=publico, equipe_execucao=equipe,
        ))
        log(f"  ativ {meta['num']} (id={atividade_id}): "
            f"público={len(publico)} equipe={len(equipe)}")

    return AcaoParticipacoes(
        processo=processo,
        total_atividades=len(ativs),
        total_publico_alvo=sum(len(a.publico_alvo) for a in ativs),
        total_equipe=sum(len(a.equipe_execucao) for a in ativs),
        atividades=ativs,
    )


async def _processar_lista(page: Page, processos: list[str],
                           log, on_processo, retry: int = 3) -> dict[str, AcaoParticipacoes]:
    """Processa uma fatia de processos numa aba (com retry por processo)."""
    res: dict[str, AcaoParticipacoes] = {}
    for proc in processos:
        for tent in range(retry):
            try:
                ap = await _coletar_processo(page, proc, log)
                res[proc] = ap
                if on_processo:
                    on_processo(ap)  # salva já, protege progresso
                break
            except Exception as e:
                if tent + 1 >= retry:
                    log(f"[{proc}] ERRO (após {retry} tentativas): {str(e)[:70]}")
                else:
                    await page.wait_for_timeout(1500 * (tent + 1))
    return res


async def _processar_todos(paginas: list[Page], processos: list[str],
                           log, on_processo) -> dict[str, AcaoParticipacoes]:
    """Divide os processos entre as abas; o que falhar ganha outra rodada, numa aba só.

    Levanta ColetaIncompleta se ainda assim faltar algum: quem chama não pode
    confundir "não consegui ler" com "não tem participações".
    """
    k = len(paginas)
    partes = await asyncio.gather(*[
        _processar_lista(pagina, processos[i::k], log, on_processo)  # round-robin
        for i, pagina in enumerate(paginas)
    ])
    resultado = {proc: ap for parte in partes for proc, ap in parte.items()}

    if faltantes := [p for p in processos if p not in resultado]:
        log(f"nova rodada para {len(faltantes)} processo(s) que falharam")
        resultado.update(await _processar_lista(paginas[0], faltantes, log, on_processo))
    if faltantes := [p for p in processos if p not in resultado]:
        raise ColetaIncompleta(faltantes)
    return resultado


async def coletar_participacoes(
    processos: list[str],
    *,
    user: str | None = None,
    senha: str | None = None,
    headless: bool = True,
    on_progress=None,
    on_processo=None,
    workers: int = 1,
) -> dict[str, AcaoParticipacoes]:
    """UM login; coleta participações de vários processos.

    workers>1 abre N abas na MESMA sessão (um único login) e divide os processos
    entre elas — validado: o estado por-aba do JSF não é clobberado. Cada aba
    roda sua fatia sequencialmente; as abas rodam concorrentes.

    on_processo(AcaoParticipacoes): callback ao concluir cada processo (save
    incremental — seguro entre abas, pois o event loop é cooperativo).

    Levanta ColetaIncompleta se algum processo falhar em todas as tentativas.
    """
    log = on_progress or (lambda _m: None)
    if not user or not senha:
        user, senha = carregar_credenciais()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        ctx = await browser.new_context(viewport={"width": 1440, "height": 900})

        # LOGIN uma única vez (cookie compartilhado por todas as abas do contexto)
        login_page = await ctx.new_page()
        await _login(login_page, user, senha)
        log(f"login OK ({len(processos)} processos, {max(1, workers)} aba(s))")

        k = max(1, min(workers, len(processos) or 1))
        paginas = [login_page] + [await ctx.new_page() for _ in range(k - 1)]
        resultado = await _processar_todos(paginas, processos, log, on_processo)

        try:  # logout best-effort
            await login_page.hover("text=Paulo")
            await login_page.wait_for_timeout(400)
            await login_page.locator("[id='logout']").click(timeout=4000)
        except Exception:
            pass
        await browser.close()
    return resultado
