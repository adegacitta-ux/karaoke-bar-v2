#!/usr/bin/env python3
"""
Testes automatizados do Karaokê Manager.

O QUE ISSO TESTA:
Os fluxos principais do index.html, rodando localmente no navegador (modo
localStorage, sem depender do Firebase real) — cobre a lógica que já causou
bugs reais no passado: prioridade da fila, unificação de nomes, o "piscar"
da tela ao votar, o fluxo de busca no YouTube, e a identificação do bar
(multi-tenant).

O QUE ISSO **NÃO** TESTA (precisa ser feito manualmente, ao vivo):
- As regras de segurança do Firebase (permission_denied só aparece com o
  banco de dados real — isso já nos pegou de surpresa uma vez, ver commit
  do bug "fila reiniciando ao votar" / regras do /karaoke).
- Login de admin de verdade (e-mail/senha real do Firebase Authentication).
- Sincronização em tempo real entre duas abas/dispositivos diferentes.

COMO RODAR:
    pip install playwright --break-system-packages
    playwright install chromium
    python3 test_karaoke.py

    (ou aponte pra outro index.html com --arquivo /caminho/index.html — a pasta
    inteira onde esse arquivo está é servida por HTTP local automaticamente)

Os testes sobem um servidor HTTP local (python -m http.server, não file://) e
esperam o Tailwind CDN carregar de verdade antes de checar qualquer coisa na
tela. Se o ambiente não tiver internet pra baixar o Tailwind, a suíte AVISA
isso claramente no terminal e roda em modo degradado (só um CSS mínimo de
compatibilidade) — não finge que testou com o Tailwind real.

Cada teste imprime PASS ou FAIL. Ao final, mostra um resumo e sai com
código de erro != 0 se algo falhou (útil pra rodar antes de qualquer deploy).
"""

import sys
import re
import json
import argparse
import functools
import http.server
import socketserver
import socket
import threading
import contextlib
import shutil
import subprocess
import tempfile
import traceback
from pathlib import Path
from datetime import datetime

from playwright.sync_api import sync_playwright


RESULTADOS = []
_AVISO_TAILWIND_JA_MOSTRADO = False
ARQUIVO_INDEX = "index.html"  # ajustado em main() se --arquivo apontar pra outro nome
CAMINHO_INDEX = None  # Path completo, ajustado em main() — usado pelos testes estáticos (sem browser)
CAMINHO_REGRAS = None  # Path completo do database.rules.json correspondente


def registrar(nome, ok, detalhe=""):
    RESULTADOS.append((nome, ok, detalhe))
    marca = "✅ PASS" if ok else "❌ FAIL"
    linha = f"{marca}  {nome}"
    if detalhe:
        linha += f"  —  {detalhe}"
    print(linha)


def _porta_livre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def servidor_http(pasta):
    """Sobe um servidor HTTP local de verdade (python -m http.server) servindo a
    pasta do projeto — mais fiel à produção (GitHub Pages serve por HTTP) do que
    abrir os arquivos direto por file://, que tem regras de navegador diferentes
    (ex: alguns comportamentos de fetch/CORS só se manifestam via http/https)."""
    porta = _porta_livre()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(pasta))
    httpd = socketserver.TCPServer(("127.0.0.1", porta), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{porta}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def aguardar_tailwind(page, timeout_ms=4000):
    """Espera o Tailwind CDN carregar e gerar as classes utilitárias DE VERDADE
    (ele injeta os estilos via JS depois que o <script> externo carrega — não é
    instantâneo). Confirma checando uma propriedade bem específica do Tailwind
    (border-radius de .rounded-2xl) que só existe se o CDN realmente rodou.

    Se não conseguir carregar dentro do tempo — tipicamente por falta de acesso à
    internet no ambiente que está rodando os testes — cai para um CSS mínimo
    (só a classe .hidden) pra não travar a suíte inteira, mas avisa isso
    CLARAMENTE no terminal, porque testar sem o Tailwind real não é equivalente:
    é um modo degradado, não a validação completa."""
    global _AVISO_TAILWIND_JA_MOSTRADO
    try:
        page.wait_for_function(
            """() => {
                const el = document.createElement('div');
                el.className = 'rounded-2xl';
                document.body.appendChild(el);
                const raio = getComputedStyle(el).borderRadius;
                el.remove();
                return raio !== '' && raio !== '0px';
            }""",
            timeout=timeout_ms,
        )
        return True
    except Exception:
        pass

    if not _AVISO_TAILWIND_JA_MOSTRADO:
        print("⚠️  AVISO: o Tailwind CDN não carregou (provavelmente sem acesso à "
              "internet neste ambiente). Os testes vão rodar com um CSS mínimo de "
              "compatibilidade (só '.hidden'), o que NÃO é equivalente a testar com "
              "o Tailwind de verdade. Rode esta suíte num ambiente com internet "
              "pra validação completa antes de qualquer deploy.")
        _AVISO_TAILWIND_JA_MOSTRADO = True
    page.add_style_tag(content=".hidden{display:none;}")
    return False


def novo_contexto_sem_firebase(browser, **opcoes):
    """Cria contexto Playwright que nunca carrega o SDK nem acessa endpoints
    Firebase reais. Deve ser usado também por testes que navegam entre páginas."""
    opcoes.setdefault("service_workers", "block")
    context = browser.new_context(**opcoes)
    # Defesa em profundidade: SDKs, Realtime Database e Authentication.
    context.route(
        re.compile(r"^https://www\.gstatic\.com/firebasejs/.*"),
        lambda route: route.abort(),
    )
    context.route(
        re.compile(r"^https://(?:[^/]+\.firebaseio\.com|[^/]+\.firebasedatabase\.app|identitytoolkit\.googleapis\.com|securetoken\.googleapis\.com)/"),
        lambda route: route.abort(),
    )
    return context


def nova_pagina(browser, base_url, bar="citta", viewport=None):
    # A suíte testa a lógica local e NUNCA deve alcançar o Firebase de produção.
    # Testes que precisam validar o modo Firebase ativam useFirebase e injetam
    # db mockado explicitamente.
    context = novo_contexto_sem_firebase(
        browser,
        viewport=viewport or {"width": 480, "height": 900},
        permissions=["notifications"],
    )
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    url = f"{base_url}/{ARQUIVO_INDEX}"
    if bar is not None:
        url += f"?bar={bar}"
    page.goto(url)
    aguardar_tailwind(page)
    page.evaluate("localStorage.clear()")
    page.reload()
    aguardar_tailwind(page)
    page.wait_for_timeout(250)

    estado_runtime = page.evaluate("""({
        useFirebase: useFirebase,
        dbNulo: db === null,
        authPronta: authPronta,
        btnEnviarDisabled: !!document.getElementById('btn-enviar')?.disabled,
        fila: fila.map(p => ({id: p.id, nome: p.nome, deviceId: p.deviceId})),
        apresentacaoAtualNula: apresentacaoAtual === null
    })""")
    print(
        f"[DIAG] nova_pagina bar={bar!r} useFirebase={estado_runtime['useFirebase']} "
        f"dbNulo={estado_runtime['dbNulo']} authPronta={estado_runtime['authPronta']} "
        f"btnEnviarDisabled={estado_runtime['btnEnviarDisabled']} fila={estado_runtime['fila']} "
        f"apresentacaoAtualNula={estado_runtime['apresentacaoAtualNula']}"
    )
    if estado_runtime["useFirebase"] or not estado_runtime["dbNulo"]:
        raise AssertionError(
            f"Isolamento Firebase falhou; estado inesperado: {estado_runtime}"
        )

    # O app fecha a fila automaticamente perto das 23h (HORARIO_LIMITE) — sem isso,
    # os testes ficam "flaky": passam de dia e falham à noite, dependendo da hora
    # real de quem rodar. Neutraliza só pros testes, não é um bug do app.
    if bar is not None:
        # Se a página já carregou com a fila "fechada" (ex: CI rodando de manhã
        # ou à noite), o botão de enviar ficou desabilitado; atualizarUI()
        # reavalia com a função neutralizada e libera o botão.
        page.evaluate("window.isFilaBloqueada = () => false; atualizarUI();")

    return context, page, erros


def preencher_pedido(page, nome, musica, artista="ArtistaX", mesa=None):
    # Atenção: o app grava o nome com capitalizarNomePedido() ("PessoaA" vira
    # "Pessoaa"). Testes que procuram o pedido pelo nome devem usar a forma gravada.
    if page.is_visible("#btn-nao-e-voce"):
        page.click("#btn-nao-e-voce")
    page.fill("#input-nome", nome)
    # O formulário atual exige número de mesa. Os testes que não precisam
    # distinguir mesas usam a mesa sintética 1; casos específicos passam mesa.
    page.fill("#input-mesa", str(mesa if mesa is not None else "1"))
    page.fill("#input-musica", musica)
    page.fill("#input-artista", artista)
    page.click("#btn-enviar")
    page.wait_for_timeout(150)


# ---------------------------------------------------------------------------

def test_sem_bar_mostra_erro(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url, bar=None)
    tem_aviso = page.evaluate("document.body.innerText.includes('Link incompleto')")
    ok = tem_aviso and not erros
    registrar("Acessar sem ?bar= mostra aviso claro (sem tela quebrada)", ok,
               f"aviso presente={tem_aviso}, erros JS={erros}")
    context.close()


DOMINIO_CITTA = "karaoke.cittaboteco.com.br"
DOMINIO_OUTRO = "outro-dominio.test"


def test_dominio_citta_sem_bar_abre_citta(browser, base_url):
    # Em karaoke.cittaboteco.com.br o endereço sem ?bar= abre o Città (QR antigo,
    # link digitado à mão). Em qualquer outro domínio continua o "Link incompleto".
    porta = base_url.rsplit(":", 1)[1]
    casos = [
        (DOMINIO_CITTA, "/", "citta", False),
        (DOMINIO_CITTA, "/index.html?mesa=5", "citta", False),
        (DOMINIO_CITTA, "/?bar=outrobar", "outrobar", False),
        (DOMINIO_CITTA, "/catalogo.html", "citta", False),
        (DOMINIO_CITTA, "/display.html", "citta", False),
        (DOMINIO_OUTRO, "/", "", True),
        (DOMINIO_OUTRO, "/catalogo.html", "", True),
        (DOMINIO_OUTRO, "/display.html", "", True),
    ]
    problemas = []
    for host, caminho, bar_esperado, aviso_esperado in casos:
        context = novo_contexto_sem_firebase(browser, viewport={"width": 390, "height": 800})
        page = context.new_page()
        erros = []
        page.on("pageerror", lambda exc: erros.append(str(exc)))
        page.goto(f"http://{host}:{porta}{caminho}")
        if not caminho.startswith("/display.html"):  # o telão não usa Tailwind
            aguardar_tailwind(page)
        page.wait_for_timeout(500)
        bar = page.evaluate("typeof BAR_ID !== 'undefined' ? BAR_ID : null")
        url_bar = page.evaluate("new URL(location.href).searchParams.get('bar') || ''")
        aviso = page.evaluate("/incompleto/i.test(document.body.innerText)")
        if bar != bar_esperado or url_bar != bar_esperado or aviso != aviso_esperado or erros:
            problemas.append(f"{host}{caminho}: bar={bar!r} url_bar={url_bar!r} aviso={aviso} erros={erros}")
        context.close()
    registrar("Domínio do Città sem ?bar= abre o Città; outros domínios mantêm o aviso",
              not problemas, "; ".join(problemas))


def test_bar_valido_carrega_sem_erros(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url, bar="citta")
    ok = len(erros) == 0
    registrar("Acessar com ?bar=citta carrega sem erros de JS", ok, f"erros={erros}")
    context.close()


def test_isolamento_entre_bares(browser, base_url):
    context, page, _ = nova_pagina(browser, base_url, bar="citta")
    preencher_pedido(page, "PessoaDoCitta", "MusicaDoCitta")
    fila_citta = page.evaluate("fila.map(p => p.nome)")
    context.close()

    context2, page2, _ = nova_pagina(browser, base_url, bar="outrobar")
    fila_outrobar = page2.evaluate("fila.map(p => p.nome)")
    context2.close()

    ok = fila_citta == ["Pessoadocitta"] and fila_outrobar == []
    registrar("Dados de um bar não vazam pra outro (?bar=citta vs ?bar=outrobar)", ok,
               f"citta={fila_citta}, outrobar={fila_outrobar}")


def test_prioridade_por_nome_e_mesa(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url)
    preencher_pedido(page, "Maria", "Musica1", mesa="5")
    preencher_pedido(page, "Maria Silva", "Musica2", mesa="5")
    preencher_pedido(page, "maria", "Musica3", mesa="5")
    prioridades = page.evaluate("fila.map(p => p.vezesCantadas)")
    # A prioridade é só "quantas vezes já cantou de verdade" — pedidos ainda
    # pendentes na fila não contam. Como essa pessoa (mesmo nome+mesa, grafias
    # diferentes) ainda não cantou nenhuma vez, as 3 entradas ficam com
    # prioridade 0 e a ordem entre elas é decidida pelo horário de chegada.
    ok = prioridades == [0, 0, 0] and not erros
    registrar("Mesma pessoa (grafias diferentes, mesma mesa) é unificada — prioridade não conta pedidos pendentes", ok,
               f"prioridades={prioridades}")
    context.close()


def test_pessoas_diferentes_mesas_diferentes_nao_se_confundem(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url)
    preencher_pedido(page, "Maria", "MusicaA", mesa="3")
    preencher_pedido(page, "Maria", "MusicaB", mesa="3")
    preencher_pedido(page, "Maria", "MusicaC", mesa="8")
    chaves = page.evaluate("""
        fila.map(p => obterChaveNome(p.nome, p.mesa))
    """)
    # As duas primeiras (mesa 3) devem gerar a MESMA chave de identidade;
    # a da mesa 8 deve gerar uma chave DIFERENTE (pessoa considerada distinta)
    ok = chaves[0] == chaves[1] and chaves[0] != chaves[2] and not erros
    registrar("Mesmo primeiro nome em mesas diferentes NÃO se confunde", ok,
               f"chaves={chaves}")
    context.close()


def test_voto_nao_reconstroi_a_tela(browser, base_url):
    """Este é o teste mais importante: replica o bug real de produção onde o
    Firebase reordena as chaves dos objetos, e isso fazia a tela toda
    piscar/recarregar a cada voto."""
    context, page, erros = nova_pagina(browser, base_url)
    preencher_pedido(page, "Carlos", "MusicaTeste")
    pedido_id = page.evaluate("fila[0]?.id ?? null")
    if pedido_id is None:
        registrar(
            "Votar NÃO reconstrói a fila/histórico na tela (mesmo com chaves reordenadas)",
            False,
            f"nenhum pedido foi criado; useFirebase={page.evaluate('useFirebase')}, "
            f"fila={page.evaluate('fila')}, erros={erros}",
        )
        context.close()
        return
    page.evaluate(f"acaoProximo({pedido_id})")
    page.wait_for_timeout(150)

    apresentacao_iniciada = page.evaluate("apresentacaoAtual !== null")
    if not apresentacao_iniciada:
        registrar(
            "Votar NÃO reconstrói a fila/histórico na tela (mesmo com chaves reordenadas)",
            False,
            f"apresentacaoAtual permaneceu null após acaoProximo; useFirebase="
            f"{page.evaluate('useFirebase')}, fila={page.evaluate('fila')}, erros={erros}",
        )
        context.close()
        return

    page.evaluate("""
        window.__tabelaRef = document.getElementById('tabela-fila');
        window.__histRef = document.getElementById('lista-historico');
    """)

    # Simula 5 votos de pessoas diferentes, com os campos do objeto em ORDEM
    # DIFERENTE a cada vez — é exatamente o que o Firebase faz na vida real
    for i, nota in enumerate([5, 4, 5, 3, 5]):
        page.evaluate(f"""
            (function() {{
                fila = fila.map(p => ({{
                    vezesCantadas: p.vezesCantadas, musica: p.musica, id: p.id,
                    nome: p.nome, artista: p.artista, mesa: p.mesa, youtubeUrl: p.youtubeUrl
                }}));
                if (!apresentacaoAtual.avaliacoes) apresentacaoAtual.avaliacoes = {{}};
                apresentacaoAtual.avaliacoes['pessoa{i}'] = {nota};
                atualizarUI();
            }})();
        """)
        page.wait_for_timeout(60)

    tabela_estavel = page.evaluate('document.getElementById("tabela-fila") === window.__tabelaRef')
    historico_estavel = page.evaluate('document.getElementById("lista-historico") === window.__histRef')
    media = page.evaluate("mediaEVotos(apresentacaoAtual.avaliacoes).media")

    ok = tabela_estavel and historico_estavel and media == 4.4 and not erros
    registrar("Votar NÃO reconstrói a fila/histórico na tela (mesmo com chaves reordenadas)", ok,
               f"tabela_estavel={tabela_estavel}, historico_estavel={historico_estavel}, media={media}")
    context.close()


def test_admin_exige_login(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url)
    autenticado_antes = page.evaluate("isAdminAuthenticated()")
    page.evaluate("switchTab('admin')")
    page.wait_for_timeout(100)
    modal_visivel = page.evaluate("!document.getElementById('admin-auth-modal').classList.contains('hidden')")
    ok = (not autenticado_antes) and modal_visivel and not erros
    registrar("Acessar aba Admin sem login mostra o modal de senha", ok,
               f"autenticado_antes={autenticado_antes}, modal_visivel={modal_visivel}")
    context.close()


def test_youtube_preenche_musica_e_libera_artista(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url)

    def mock_youtube(route):
        route.fulfill(
            status=200, content_type="application/json",
            body='{"items": [{"id": {"videoId": "abc123"}, "snippet": {"title": "Evidencias - Chitaozinho e Xororo (Karaoke)", "channelTitle": "C", "thumbnails": {"default": {"url": "https://via.placeholder.com/120"}}}}]}'
        )
    page.route("**/youtube/v3/search**", mock_youtube)

    page.fill("#input-nome", "Joao")
    page.click("#btn-abrir-youtube")
    page.wait_for_timeout(150)
    page.fill("#youtube-busca-input", "Evidencias")
    page.evaluate("buscarNoYoutube()")
    page.wait_for_timeout(400)
    page.click("#youtube-resultados button >> nth=0")
    page.wait_for_timeout(150)

    musica_preenchida = page.evaluate("document.getElementById('input-musica').value")
    artista_obrigatorio = page.evaluate("document.getElementById('input-artista').required")

    ok = "Evidencias" in musica_preenchida and artista_obrigatorio is False and not erros
    registrar("Selecionar vídeo do YouTube preenche a música e libera o artista", ok,
               f"musica='{musica_preenchida}', artista_obrigatorio={artista_obrigatorio}")
    context.close()


def test_media_de_avaliacoes(browser, base_url):
    context, page, erros = nova_pagina(browser, base_url)
    media = page.evaluate("mediaEVotos({a: 5, b: 4, c: 5, d: 3, e: 5}).media")
    votos = page.evaluate("mediaEVotos({a: 5, b: 4, c: 5, d: 3, e: 5}).votos")
    ok = media == 4.4 and votos == 5 and not erros
    registrar("Cálculo da média de avaliações está correto", ok, f"media={media}, votos={votos}")
    context.close()


def test_ordenar_fila_por_vezes_cantadas_e_ordem_de_chegada(browser, base_url):
    """A fila prioriza quem cantou menos; em empate, respeita a chegada,
    inclusive o fallback para timestamp dos pedidos antigos. Ausentes seguem no fim."""
    context, page, erros = nova_pagina(browser, base_url)
    agora = page.evaluate("Date.now()")
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'Veterana', mesa: null, musica: 'M1', artista: 'X',
              deviceId: 'device-veterana', timestamp: {agora - 7200000},
              timestampFila: {agora - 7200000}, vezesCantadas: 2, youtubeUrl: null}},
            {{id: 2, nome: 'Recente', mesa: null, musica: 'M2', artista: 'X',
              deviceId: 'device-recente', timestamp: {agora - 60000},
              timestampFila: {agora - 60000}, vezesCantadas: 0, youtubeUrl: null}},
            {{id: 3, nome: 'EmpateAntigo', mesa: null, musica: 'M3', artista: 'X',
              deviceId: 'device-empate-antigo', timestamp: {agora - 120000},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 4, nome: 'Ausente', mesa: null, musica: 'M4', artista: 'X',
              deviceId: 'device-ausente', timestamp: {agora - 180000},
              timestampFila: {agora - 180000}, vezesCantadas: 0, youtubeUrl: null,
              ausenteDesde: {agora}}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    ids_ordem = page.evaluate("fila.map(p => p.id)")
    # Veterana espera há 120 min (>= 75): entra no grupo dos atrasados e, pela
    # alternância, vem antes dos normais (que seguem por cantadas e chegada).
    ok = ids_ordem == [1, 3, 2, 4] and not erros
    registrar("Fila ordena por vezes cantadas, chegada, alterna atrasados e mantém ausentes no final", ok,
               f"ids_ordem={ids_ordem}")
    context.close()


# --- Alternância atrasados (>= 75 min) x normais --------------------------
# Todos os testes abaixo rodam com ?bar=teste2 (nunca ?bar=citta).

_MIN = 60000


def _pedido_js(id_, nome, device, minutos_atras, agora, vezes=0, extra=""):
    ts = agora - int(minutos_atras * _MIN)
    return (f"{{id: {id_}, nome: '{nome}', mesa: null, musica: 'M{id_}', artista: 'X', "
            f"deviceId: '{device}', timestamp: {ts}, timestampFila: {ts}, "
            f"vezesCantadas: {vezes}, youtubeUrl: null{extra}}}")


def _montar_fila(page, pedidos_js, antes=""):
    page.evaluate(f"""
        {antes}
        fila = [{', '.join(pedidos_js)}];
        ordenarFila();
        atualizarUI();
    """)
    return page.evaluate("fila.map(p => p.id)")


def test_alternancia_atrasado_a_frente_de_tres_novos(browser, base_url):
    """(a) 3 pessoas novas (0 cantadas, < 75 min) + 1 pessoa com 2 cantadas
    esperando 80 min -> atrasado, novo, novo, novo. A lista pública mostra o
    motivo de espera no atrasado que está à frente de quem cantou menos."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    ids = _montar_fila(page, [
        _pedido_js(1, 'Nova1', 'dev-n1', 30, agora),
        _pedido_js(2, 'Nova2', 'dev-n2', 20, agora),
        _pedido_js(3, 'Nova3', 'dev-n3', 10, agora),
        _pedido_js(4, 'Veterana', 'dev-v', 80, agora, vezes=2),
    ])
    motivo = page.evaluate(
        "document.querySelector('#proximos-list li')?.innerText || ''")
    esperado_motivo = page.evaluate("t('proximos_motivo_atrasado', {minutos: 80})")
    ok = ids == [4, 1, 2, 3] and esperado_motivo in motivo and not erros
    registrar("Alternância: atrasado (2 cantadas, 80 min) vem antes de 3 novos, com motivo de espera",
               ok, f"ids={ids}, motivo={motivo!r}, esperado={esperado_motivo!r}, erros={erros}")
    context.close()


def test_alternancia_dois_atrasados_dois_novos(browser, base_url):
    """(b) 2 atrasados + 2 novos -> atrasado, novo, atrasado, novo."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    ids = _montar_fila(page, [
        _pedido_js(1, 'Nova1', 'dev-n1', 10, agora),
        _pedido_js(2, 'Nova2', 'dev-n2', 5, agora),
        _pedido_js(3, 'Atrasada1', 'dev-a1', 90, agora, vezes=1),
        _pedido_js(4, 'Atrasada2', 'dev-a2', 80, agora, vezes=2),
    ])
    ok = ids == [3, 1, 4, 2] and not erros
    registrar("Alternância: 2 atrasados + 2 novos ficam atrasado, novo, atrasado, novo", ok,
               f"ids={ids}")
    context.close()


def test_sem_atrasados_ordem_igual_a_regra_anterior(browser, base_url):
    """(c) Sem nenhum atrasado, a ordem é a de sempre: vezesCantadas e chegada.
    Quando um grupo acaba (aqui, o dos atrasados nem existe), o outro segue
    na própria ordem."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    ids = _montar_fila(page, [
        _pedido_js(1, 'Duas', 'dev-1', 70, agora, vezes=2),
        _pedido_js(2, 'Uma', 'dev-2', 60, agora, vezes=1),
        _pedido_js(3, 'ZeroTarde', 'dev-3', 5, agora),
        _pedido_js(4, 'ZeroCedo', 'dev-4', 40, agora),
    ])
    ok = ids == [4, 3, 2, 1] and not erros
    registrar("Sem atrasados, a fila mantém a ordem por cantadas e chegada", ok, f"ids={ids}")

    # Um grupo acaba: 1 atrasado + 3 normais -> atrasado e depois normais em ordem.
    ids2 = _montar_fila(page, [
        _pedido_js(1, 'Duas', 'dev-1', 70, agora, vezes=2),
        _pedido_js(2, 'Uma', 'dev-2', 60, agora, vezes=1),
        _pedido_js(3, 'ZeroTarde', 'dev-3', 5, agora),
        _pedido_js(5, 'Atrasada', 'dev-5', 100, agora, vezes=3),
    ])
    ok2 = ids2 == [5, 3, 2, 1] and not erros
    registrar("Quando o grupo dos atrasados acaba, os normais seguem na própria ordem", ok2,
               f"ids={ids2}")
    context.close()


def test_alternancia_nao_cola_mesma_pessoa_entre_grupos(browser, base_url):
    """(d) Mesma pessoa com um pedido atrasado e um normal: os dois não
    aparecem seguidos quando há outra pessoa no mesmo grupo da vez."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    ids = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 80, agora, vezes=1),   # atrasado
        _pedido_js(2, 'PessoaB', 'dev-b', 78, agora, vezes=1),   # atrasado
        _pedido_js(3, 'PessoaA', 'dev-a', 5, agora, vezes=1),    # normal
        _pedido_js(4, 'PessoaC', 'dev-c', 3, agora, vezes=1),    # normal
    ])
    ok = ids == [1, 4, 2, 3] and not erros
    registrar("Alternância evita a mesma pessoa seguida usando outro pedido do mesmo grupo", ok,
               f"ids={ids}")

    # Sem alternativa no grupo da vez, aceita a repetição (não troca de grupo).
    ids2 = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 80, agora, vezes=1),   # atrasado
        _pedido_js(2, 'PessoaB', 'dev-b', 78, agora, vezes=1),   # atrasado
        _pedido_js(3, 'PessoaA', 'dev-a', 5, agora, vezes=1),    # único normal
    ])
    ok2 = ids2 == [1, 3, 2] and not erros
    registrar("Sem alternativa no mesmo grupo, a repetição é aceita sem trocar de grupo", ok2,
               f"ids={ids2}")
    context.close()


def test_ultimo_cantor_no_topo_troca_dentro_do_mesmo_grupo(browser, base_url):
    """(e) Último cantor no topo é trocado por alguém do MESMO grupo; se não
    houver ninguém elegível no grupo do topo, ele continua no topo (a
    alternativa nunca vem do outro grupo)."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    chave_a = "ultimoCantorKey = obterChaveAntiSequencia({id: 1, deviceId: 'dev-a'});"
    ids = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 90, agora, vezes=1),   # atrasado
        _pedido_js(2, 'PessoaB', 'dev-b', 80, agora, vezes=1),   # atrasado
        _pedido_js(3, 'PessoaN', 'dev-n', 2, agora),             # normal
    ], antes=chave_a)
    ok = ids == [2, 3, 1] and not erros
    registrar("Último cantor no topo é trocado por alguém do mesmo grupo (atrasados)", ok,
               f"ids={ids}")

    ids2 = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 90, agora, vezes=1),   # único atrasado
        _pedido_js(3, 'PessoaN', 'dev-n', 2, agora),             # normal
    ], antes=chave_a)
    ok2 = ids2 == [1, 3] and not erros
    registrar("Último cantor no topo não é trocado por alguém de outro grupo", ok2,
               f"ids={ids2}")
    context.close()


def test_telao_usa_a_mesma_alternancia_do_dj(browser, base_url):
    """O telão (display.html) tem a própria cópia da ordenação; ela precisa
    produzir a mesma ordem que ordenarFila() do DJ com atrasados e normais."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")
    pedidos = [
        _pedido_js(1, 'Nova1', 'dev-n1', 10, agora),
        _pedido_js(2, 'Nova2', 'dev-n2', 5, agora),
        _pedido_js(3, 'PessoaA', 'dev-a', 90, agora, vezes=1),
        _pedido_js(4, 'PessoaB', 'dev-b', 80, agora, vezes=1),
        _pedido_js(5, 'PessoaA', 'dev-a', 4, agora, vezes=1),
        _pedido_js(6, 'Ausente', 'dev-x', 100, agora, extra=f", ausenteDesde: {agora}"),
    ]
    ultimo = "{id: 99, deviceId: 'dev-a'}"
    ids_dj = _montar_fila(page, pedidos, antes=f"ultimoCantorKey = obterChaveAntiSequencia({ultimo});")
    ids_dj_ativos = [i for i in ids_dj if i != 6]
    context.close()

    context2 = novo_contexto_sem_firebase(browser, viewport={"width": 1280, "height": 720})
    page2 = context2.new_page()
    erros2 = []
    page2.on("pageerror", lambda exc: erros2.append(str(exc)))
    page2.goto(f"{base_url}/display.html?bar=teste2")
    page2.wait_for_timeout(300)
    ids_telao = page2.evaluate(
        f"ordenarFilaDoTelão([{', '.join(pedidos)}], {ultimo}).map(p => p.id)")
    ok = ids_telao == ids_dj_ativos == [4, 1, 3, 2, 5] and not erros and not erros2
    registrar("Telão usa a mesma alternância atrasados/normais do DJ", ok,
               f"dj={ids_dj_ativos}, telao={ids_telao}, erros={erros}")
    context2.close()

def test_anti_sequencia_continua_ativa_com_pedidos_atrasados(browser, base_url):
    """Regressão do bug conhecido: na versão com prioridade numérica, um pedido
    que passava de MINUTOS_ESPERA_MAXIMA ganhava prioridade -Infinity, a
    diferença de prioridade ficava sempre acima do limiar da troca
    anti-sequência e a proteção era desligada na prática. Com os grupos
    atrasados/normais não existe mais esse cálculo: a mesma pessoa continua
    separada quando há pedidos atrasados, tanto dentro do grupo quanto no topo
    logo após ela cantar."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    agora = page.evaluate("Date.now()")

    # Dois pedidos atrasados da mesma pessoa + um atrasado de outra pessoa.
    ids = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 120, agora, vezes=1),
        _pedido_js(2, 'PessoaA', 'dev-a', 110, agora, vezes=1),
        _pedido_js(3, 'PessoaB', 'dev-b', 90, agora, vezes=1),
    ])
    ok = ids == [1, 3, 2] and not erros
    registrar("Anti-sequência separa a mesma pessoa entre pedidos atrasados", ok, f"ids={ids}")

    # Só atrasados: um da mesma pessoa que acabou de cantar e outro de outra
    # pessoa, com espera muito maior para quem repetiria (o caso que antes
    # caía no -Infinity).
    ids2 = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 300, agora, vezes=1),
        _pedido_js(3, 'PessoaB', 'dev-b', 76, agora, vezes=1),
    ], antes="ultimoCantorKey = obterChaveAntiSequencia({id: 1, deviceId: 'dev-a'});")
    ok2 = ids2 == [3, 1] and not erros
    registrar("Último cantor atrasado há muito tempo não volta ao topo se há outro atrasado", ok2,
               f"ids={ids2}")

    # Pedido atrasado da mesma pessoa do topo vs. normal de outra pessoa.
    ids3 = _montar_fila(page, [
        _pedido_js(1, 'PessoaA', 'dev-a', 200, agora, vezes=1),
        _pedido_js(2, 'PessoaA', 'dev-a', 100, agora, vezes=1),
        _pedido_js(4, 'PessoaC', 'dev-c', 5, agora),
    ])
    ok3 = ids3 == [1, 4, 2] and not erros
    registrar("Pedidos atrasados da mesma pessoa não ficam colados quando há um normal", ok3,
               f"ids={ids3}")
    context.close()


def test_subir_descer_ordem_livre_do_dj(browser, base_url):
    """O DJ move qualquer pedido para cima ou para baixo, sem regra de grupo
    (atrasado/normal) nem de vezes cantadas, e o ajuste não se desfaz sozinho.
    Pedido novo entra pela regra automática; o ajuste do DJ continua valendo."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    alertas = []
    page.on("dialog", lambda d: (alertas.append(d.message), d.dismiss()))
    agora = page.evaluate("Date.now()")
    ids = _montar_fila(page, [
        _pedido_js(1, 'Atrasada', 'dev-a', 80, agora, vezes=2),
        _pedido_js(2, 'Normal1', 'dev-n1', 20, agora),
        _pedido_js(3, 'Normal2', 'dev-n2', 10, agora),
    ])
    # [1(A), 2(N), 3(N)] -> sobe o 3 duas vezes: vai para o topo
    page.evaluate("acaoSubir(3)")
    page.wait_for_timeout(50)
    page.evaluate("acaoSubir(3)")
    page.wait_for_timeout(50)
    topo = page.evaluate("fila.map(p => p.id)")
    # Desce o 1 (atrasado) para o fim, passando por um normal
    page.evaluate("acaoPular(1)")
    page.wait_for_timeout(50)
    page.evaluate("acaoPular(1)")
    page.wait_for_timeout(50)
    fim = page.evaluate("fila.map(p => p.id)")
    # Ajuste não se desfaz (o antigo restaurava em ~9s)
    page.wait_for_timeout(9500)
    page.evaluate("ordenarFila()")
    depois = page.evaluate("fila.map(p => p.id)")
    # Pedido novo, nunca cantou, entra pela regra; ajustes do DJ continuam
    page.evaluate(f"""
        fila.push({{id: 4, nome: 'Novo', mesa: '9', musica: 'M', artista: 'X',
            deviceId: 'dev-novo', timestamp: {agora}, timestampFila: {agora},
            vezesCantadas: 0, youtubeUrl: null}});
        ordenarFila();
    """)
    com_novo = page.evaluate("fila.map(p => p.id)")

    ok = (ids == [1, 2, 3]
          and topo == [3, 1, 2]
          and fim == [3, 2, 1]
          and depois == [3, 2, 1]
          and com_novo.index(3) < com_novo.index(2) < com_novo.index(1)
          and 4 in com_novo
          and not alertas and not erros)
    registrar("DJ sobe/desce qualquer pedido sem regra e o ajuste permanece", ok,
               f"inicial={ids}, topo={topo}, fim={fim}, depois={depois}, com_novo={com_novo}, "
               f"alertas={alertas}, erros={erros}")
    context.close()

def test_fila_evita_pedidos_consecutivos_da_mesma_pessoa(browser, base_url):
    """Dois pedidos da mesma identidade não ficam colados quando há outro
    cantor ativo, mesmo que a prioridade seja diferente."""
    context, page, erros = nova_pagina(browser, base_url)

    agora = page.evaluate("Date.now()")
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'PessoaA', mesa: null, musica: 'MusicaA1', artista: 'X',
              deviceId: 'device-a', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 2, nome: 'PessoaA', mesa: null, musica: 'MusicaA2', artista: 'X',
              deviceId: 'device-a', timestamp: {agora + 1000}, timestampFila: {agora + 1000},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 3, nome: 'PessoaB', mesa: null, musica: 'MusicaB1', artista: 'X',
              deviceId: 'device-b', timestamp: {agora + 2000}, timestampFila: {agora + 2000},
              vezesCantadas: 0, youtubeUrl: null}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    ids_ordem = page.evaluate("fila.map(p => p.id)")
    ok = ids_ordem == [1, 3, 2] and not erros
    registrar("Pedidos consecutivos da mesma pessoa são separados pelo próximo pedido de outra pessoa", ok,
               f"ids_ordem={ids_ordem}")
    context.close()


def test_fila_mantem_sequencia_quando_so_sobra_a_mesma_pessoa(browser, base_url):
    """Se TODOS os pedidos restantes na fila são da mesma pessoa, não tem outra
    pessoa pra trazer pra frente — a sequência é mantida (não dá pra evitar)."""
    context, page, erros = nova_pagina(browser, base_url)

    agora = page.evaluate("Date.now()")
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'PessoaA', mesa: null, musica: 'MusicaA1', artista: 'X',
              deviceId: 'device-a', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 2, nome: 'PessoaA', mesa: null, musica: 'MusicaA2', artista: 'X',
              deviceId: 'device-a', timestamp: {agora + 1000}, timestampFila: {agora + 1000},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 3, nome: 'PessoaA', mesa: null, musica: 'MusicaA3', artista: 'X',
              deviceId: 'device-a', timestamp: {agora + 2000}, timestampFila: {agora + 2000},
              vezesCantadas: 0, youtubeUrl: null}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    ids_ordem = page.evaluate("fila.map(p => p.id)")
    ok = ids_ordem == [1, 2, 3] and not erros
    registrar("Fila com pedidos só da mesma pessoa mantém a sequência (não tem como evitar)", ok,
               f"ids_ordem={ids_ordem}")
    context.close()


def test_fila_separa_mesma_pessoa_mesmo_com_prioridade_muito_diferente(browser, base_url):
    """A anti-sequência deve intercalar outro cantor ativo mesmo quando ele
    tem mais vezesCantadas; o pedido repetido só é adiado uma posição."""
    context, page, erros = nova_pagina(browser, base_url)

    agora = page.evaluate("Date.now()")
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'PessoaA', mesa: null, musica: 'MusicaA1', artista: 'X',
              deviceId: 'device-a', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 2, nome: 'PessoaA', mesa: null, musica: 'MusicaA2', artista: 'X',
              deviceId: 'device-a', timestamp: {agora + 1000}, timestampFila: {agora + 1000},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 3, nome: 'PessoaB', mesa: null, musica: 'MusicaB1', artista: 'X',
              deviceId: 'device-b', timestamp: {agora + 2000}, timestampFila: {agora + 2000},
              vezesCantadas: 5, youtubeUrl: null}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    ids_ordem = page.evaluate("fila.map(p => p.id)")
    ok = ids_ordem == [1, 3, 2] and not erros
    registrar("Anti-sequência intercala outro cantor mesmo com prioridade diferente", ok,
               f"ids_ordem={ids_ordem}")
    context.close()


def test_identidade_anti_sequencia_prioriza_uid_sobre_deviceid(browser, base_url):
    """Pedidos com o mesmo criadoPor são a mesma identidade anti-sequência
    mesmo se vierem de deviceIds diferentes; UIDs diferentes continuam separados."""
    context, page, erros = nova_pagina(browser, base_url)
    resultado = page.evaluate("""
        ({
            mesmaPessoa: obterChaveAntiSequencia({
                id: 1, criadoPor: 'uid-compartilhado', deviceId: 'device-a'
            }) === obterChaveAntiSequencia({
                id: 2, criadoPor: 'uid-compartilhado', deviceId: 'device-b'
            }),
            pessoasDiferentes: obterChaveAntiSequencia({
                id: 3, nome: 'Camila', criadoPor: 'uid-a', deviceId: 'device-a'
            }) !== obterChaveAntiSequencia({
                id: 4, nome: 'CAMILA', criadoPor: 'uid-b', deviceId: 'device-b'
            }),
            nomeComCaixaDiferenteMesmoDevice: obterChaveAntiSequencia({
                id: 5, nome: 'Camila', deviceId: 'device-x'
            }) === obterChaveAntiSequencia({
                id: 6, nome: 'CAMILA', deviceId: 'device-x'
            })
        })
    """)
    ok = all(resultado.values()) and not erros
    registrar("Identidade anti-sequência usa UID quando disponível e não une UIDs distintos",
               ok, f"resultado={resultado}, erros={erros}")
    context.close()


def test_finalizar_apresentacao_nao_deixa_mesma_pessoa_como_proxima(browser, base_url):
    """Regressão (bug real com Tharik e Gabriel): desfazerSequenciasConsecutivas
    só comparava fila[i] com fila[i-1], nunca fila[0] com quem tinha ACABADO de
    sair do palco — essa pessoa não está mais dentro de "fila" pra comparar.
    Se ela tinha outro pedido com prioridade próxima do topo, ele subia pra
    fila[0] e ela era chamada de novo em seguida, quebrando a regra
    anti-sequência na prática. O fix guarda a chave de quem acabou de terminar
    (capturada ANTES de zerar apresentacaoAtual) na variável global
    ultimoCantorKey, que desfazerSequenciasConsecutivas() consulta sozinha —
    precisa ser global, e não um parâmetro só das chamadas de ordenarFila() em
    acaoProximo/acaoFinalizarApresentacao, porque atualizarUI() TAMBÉM chama
    ordenarFila() sozinha (sem esse contexto) logo em seguida."""
    context, page, erros = nova_pagina(browser, base_url)

    agora = page.evaluate("Date.now()")

    # PessoaX tem 2 pedidos na fila (mesmo deviceId); PessoaY tem 1, chegou
    # antes e sem nunca ter cantado.
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'PessoaX', mesa: null, musica: 'MusicaX1', artista: 'A',
              deviceId: 'device-x', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 2, nome: 'PessoaX', mesa: null, musica: 'MusicaX2', artista: 'A',
              deviceId: 'device-x', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 3, nome: 'PessoaY', mesa: null, musica: 'MusicaY1', artista: 'A',
              deviceId: 'device-y', timestamp: {agora - 500}, timestampFila: {agora - 500},
              vezesCantadas: 0, youtubeUrl: null}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    # PessoaX começa a cantar MusicaX1 — isso já incrementa vezesCantadas do
    # pedido restante dela (MusicaX2) pra 1 (ver acaoProximo).
    page.evaluate("acaoProximo(1)")

    page.evaluate("acaoFinalizarApresentacao()")
    page.wait_for_timeout(150)

    ordem_final = page.evaluate("fila.map(p => p.deviceId)")

    # Sem o fix, fila[0] seria 'device-x' de novo (MusicaX2) logo depois dela
    # ter acabado de cantar MusicaX1 — a checagem abaixo é a que capturava o
    # bug relatado.
    ok = (ordem_final[0] == 'device-y' and not erros)
    registrar("Fila não repete a mesma pessoa como próxima logo após ela finalizar", ok,
               f"apos_finalizar={ordem_final}")
    context.close()


def test_finalizar_apresentacao_mantem_no_topo_se_so_sobra_a_mesma_pessoa(browser, base_url):
    """Mesmo cenário do teste acima, mas sem ninguém mais na fila além dos
    outros pedidos de quem acabou de cantar — não tem outra pessoa pra trazer
    pra frente, então a exceção de fila[0] em desfazerSequenciasConsecutivas
    não deve fazer nada (nem quebrar): a sequência é mantida."""
    context, page, erros = nova_pagina(browser, base_url)

    agora = page.evaluate("Date.now()")
    page.evaluate(f"""
        fila = [
            {{id: 1, nome: 'PessoaX', mesa: null, musica: 'MusicaX1', artista: 'A',
              deviceId: 'device-x', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}},
            {{id: 2, nome: 'PessoaX', mesa: null, musica: 'MusicaX2', artista: 'A',
              deviceId: 'device-x', timestamp: {agora}, timestampFila: {agora},
              vezesCantadas: 0, youtubeUrl: null}}
        ];
        ordenarFila();
        atualizarUI();
    """)

    page.evaluate("acaoProximo(1)")
    page.evaluate("acaoFinalizarApresentacao()")
    page.wait_for_timeout(150)

    ordem_final = page.evaluate("fila.map(p => p.deviceId)")
    ok = (ordem_final == ['device-x'] and not erros)
    registrar("Sem outra pessoa na fila, o pedido restante da mesma pessoa é mantido no topo", ok,
               f"apos_finalizar={ordem_final}")
    context.close()


def test_suspeita_fila_curta_conta_ausentes_como_gente_esperando(browser, base_url):
    """[Combinação: LIMITE_PEDIDOS_ATIVOS_POR_DEVICE (teto de créditos) +
    LIMIAR_FILA_CURTA (bypass de fila curta), ambos em podeAdicionarPedido()
    ~linha 2680] Fix: outrasPessoasNaFila (~linha 2683) agora filtra quem
    está marcado `ausenteDesde` — pedidos de gente que nem está esperando de
    verdade (ausente) não contam mais como "gente na fila" pro cálculo de
    fila curta, então o bypass libera um device que já bateu o teto de
    créditos quando, na prática, ninguém mais está esperando. Este teste
    documentava a suspeita (sistema bloqueava indevidamente); agora documenta
    o fix, confirmando que o pedido extra é liberado."""
    context, page, erros = nova_pagina(browser, base_url, bar="TESTE")

    limite = page.evaluate("LIMITE_PEDIDOS_ATIVOS_POR_DEVICE")
    limiar_fila_curta = page.evaluate("LIMIAR_FILA_CURTA")

    # limiar_fila_curta pedidos de OUTROS devices, todos ausentes — ninguém
    # realmente esperando.
    page.evaluate(f"""
        fila = Array.from({{length: {limiar_fila_curta}}}, (_, i) => ({{
            id: 9000 + i, nome: 'Ausente' + i, mesa: null, musica: 'MusicaAusente' + i,
            artista: 'X', deviceId: 'outro-device-' + i,
            timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0,
            youtubeUrl: null, ausenteDesde: Date.now()
        }}));
        atualizarUI();
    """)

    # Device A bate o teto de créditos.
    for i in range(limite):
        preencher_pedido(page, "MesmoDispositivo", f"MinhaMusica{i}")
    total_antes = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")

    bloqueou = {"sim": False}
    page.on("dialog", lambda dialog: (bloqueou.__setitem__("sim", True), dialog.accept()))
    preencher_pedido(page, "MesmoDispositivo", "MusicaQueDeveriaSerLiberadaSeAusentesNaoContassem")
    total_depois = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")

    # Com todos os pedidos de OUTROS devices ausentes, a fila ativa está curta:
    # o bypass deve liberar o pedido extra mesmo após o teto normal de créditos.
    # A expectativa anterior contradizia este comentário e a regra documentada.
    ok = (total_antes == limite
          and total_depois == limite + 1
          and not bloqueou["sim"]
          and not erros)
    registrar("Pedidos ausentes não contam no bypass de fila curta (pedido extra é liberado)", ok,
               f"limite={limite}, limiar_fila_curta={limiar_fila_curta}, "
               f"antes={total_antes}, depois={total_depois}, bloqueou={bloqueou['sim']}")
    context.close()


def test_calcular_tempo_estimado_ignora_ausentes(browser, base_url):
    """calcularTempoEstimado() (~linha 3643) usa filaAtiva().length, não
    fila.length — ausentes não contam como tempo de espera real, senão a fila
    pode ser bloqueada perto do fechamento mesmo tendo poucas pessoas ativas
    esperando de verdade. Com N pedidos ativos + M ausentes, o tempo estimado
    deve ser N * TEMPO_MEDIO_MUSICA, ignorando os M ausentes — e o número
    exibido em #admin-total-fila (painel do DJ) deve bater com esse N."""
    context, page, erros = nova_pagina(browser, base_url)

    tempo_medio = page.evaluate("TEMPO_MEDIO_MUSICA")

    n_ativos = 3
    m_ausentes = 4

    page.evaluate(f"""
        fila = [
            ...Array.from({{length: {n_ativos}}}, (_, i) => ({{
                id: 1000 + i, nome: 'Ativo' + i, mesa: null, musica: 'MusicaAtivo' + i,
                artista: 'X', deviceId: 'device-ativo-' + i,
                timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0,
                youtubeUrl: null, ausenteDesde: null
            }})),
            ...Array.from({{length: {m_ausentes}}}, (_, i) => ({{
                id: 2000 + i, nome: 'Ausente' + i, mesa: null, musica: 'MusicaAusente' + i,
                artista: 'X', deviceId: 'device-ausente-' + i,
                timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0,
                youtubeUrl: null, ausenteDesde: Date.now()
            }}))
        ];
        atualizarUI();
    """)

    tempo_estimado = page.evaluate("calcularTempoEstimado()")
    total_fila_exibido = page.evaluate("document.getElementById('admin-total-fila').innerText")

    esperado = n_ativos * tempo_medio
    ok = (tempo_estimado == esperado and int(total_fila_exibido) == n_ativos and not erros)
    registrar("calcularTempoEstimado() ignora ausentes (só conta fila ativa)", ok,
              f"n_ativos={n_ativos}, m_ausentes={m_ausentes}, tempo_medio={tempo_medio}, "
              f"tempo_estimado={tempo_estimado}, esperado={esperado}, total_fila_exibido={total_fila_exibido}")
    context.close()


def test_marcar_ausente_remove_da_ordenacao_normal(browser, base_url):
    """"Marcar Ausente" (quando o DJ chama e a pessoa não aparece) precisa
    sumir da fila ativa/ordenada e da lista pública "Próximos" — mas sem
    apagar o pedido de verdade: ele continua em "fila" e aparece na seção
    "Ausentes" do painel do DJ, esperando o "Voltou"."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "PessoaA", "MusicaA")
    preencher_pedido(page, "PessoaB", "MusicaB")

    id_a = page.evaluate("fila.find(p => p.nome === 'Pessoaa').id")
    page.evaluate(f"acaoMarcarAusente({id_a})")
    page.wait_for_timeout(100)

    ainda_existe_na_fila = page.evaluate("fila.some(p => p.nome === 'Pessoaa')")
    tem_ausente_desde = page.evaluate("fila.find(p => p.nome === 'Pessoaa').ausenteDesde !== null")
    fora_da_fila_ativa = page.evaluate("!filaAtiva().some(p => p.nome === 'Pessoaa')")
    tabela_dj_sem_ausente = page.evaluate("!document.getElementById('tabela-fila').innerText.includes('PessoaA')")
    lista_publica_sem_ausente = page.evaluate("!document.getElementById('proximos-list').innerText.includes('Pessoaa')")
    secao_ausentes_visivel = page.evaluate("!document.getElementById('card-ausentes').classList.contains('hidden')")
    secao_ausentes_lista_o_pedido = page.evaluate("document.getElementById('lista-ausentes').innerText.includes('Pessoaa')")

    ok = (ainda_existe_na_fila and tem_ausente_desde and fora_da_fila_ativa
          and tabela_dj_sem_ausente and lista_publica_sem_ausente
          and secao_ausentes_visivel and secao_ausentes_lista_o_pedido and not erros)
    registrar("Marcar Ausente some da fila ativa sem apagar o pedido", ok,
               f"ainda_existe_na_fila={ainda_existe_na_fila}, tem_ausente_desde={tem_ausente_desde}, "
               f"fora_da_fila_ativa={fora_da_fila_ativa}, tabela_dj_sem_ausente={tabela_dj_sem_ausente}, "
               f"lista_publica_sem_ausente={lista_publica_sem_ausente}, secao_ausentes_visivel={secao_ausentes_visivel}, "
               f"secao_ausentes_lista_o_pedido={secao_ausentes_lista_o_pedido}")
    context.close()


def test_voltar_recalcula_timestampfila_preservando_posicao_relativa(browser, base_url):
    """"Voltou" precisa somar o tempo que a pessoa ficou ausente ao
    timestampFila (como se o relógio de espera tivesse pausado durante a
    ausência) — a prioridade dela relativa a quem NUNCA ficou ausente deve
    ficar exatamente igual à de antes de ausentar, sem furar nem perder
    lugar."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "PessoaA", "MusicaA")
    id_a = page.evaluate("fila.find(p => p.nome === 'Pessoaa').id")

    minutos_credito_antes = 3   # quanto PessoaA já tinha esperado antes de ausentar
    minutos_ausente = 12        # quanto tempo ela ficou ausente
    minutos_credito_pessoa_b = 5  # referência fixa, nunca ausente, pra comparar a posição relativa

    # PessoaB é de outro dispositivo (senão a identidade seria a mesma de
    # PessoaA — ver obterChaveIdentidade) e serve só de referência estável:
    # o teste nunca mais mexe no timestampFila dela depois disso.
    page.evaluate(f"""
        fila.push({{
            id: 999001, nome: 'PessoaB', mesa: null, musica: 'MusicaB', artista: 'X',
            deviceId: 'device-pessoab-outro-aparelho',
            timestamp: Date.now(), timestampFila: Date.now() - {minutos_credito_pessoa_b} * 60 * 1000,
            vezesCantadas: 0, youtubeUrl: null, ausenteDesde: null
        }});
        // PessoaA já tinha {minutos_credito_antes} min de espera acumulada
        // antes de ser marcada ausente.
        fila.find(p => p.id === {id_a}).timestampFila = Date.now() - {minutos_credito_antes} * 60 * 1000;
        ordenarFila();
        atualizarUI();
    """)
    ordem_antes = page.evaluate("fila.map(p => p.nome)")

    page.evaluate(f"acaoMarcarAusente({id_a})")
    # Simula os {minutos_ausente} minutos de ausência reescrevendo
    # "ausenteDesde" pro passado — mesma técnica usada nos outros testes pra
    # simular espera sem precisar esperar de verdade.
    page.evaluate(f"""
        fila.find(p => p.id === {id_a}).ausenteDesde = Date.now() - {minutos_ausente} * 60 * 1000;
    """)

    timestampfila_antes = page.evaluate(f"fila.find(p => p.id === {id_a}).timestampFila")
    page.evaluate(f"acaoVoltouAusencia({id_a})")

    pedido_a_depois = page.evaluate(f"fila.find(p => p.id === {id_a})")
    timestampfila_depois = pedido_a_depois["timestampFila"]
    ausente_desde_depois = pedido_a_depois["ausenteDesde"]

    diferenca_minutos = (timestampfila_depois - timestampfila_antes) / 60000
    tempo_somado_corretamente = abs(diferenca_minutos - minutos_ausente) < 0.2

    ordem_depois = page.evaluate("fila.map(p => p.nome)")

    ok = (ausente_desde_depois is None and tempo_somado_corretamente
          and ordem_antes == ["PessoaB", "Pessoaa"] and ordem_depois == ordem_antes and not erros)
    registrar("Voltou soma o tempo ausente ao timestampFila e preserva a posição relativa", ok,
               f"diferenca_minutos={diferenca_minutos:.2f} (esperado {minutos_ausente}), "
               f"ordem_antes={ordem_antes}, ordem_depois={ordem_depois}")
    context.close()


def test_timeout_ausente_remove_automaticamente(browser, base_url):
    """No modo local, um pedido ausente há mais de MINUTOS_MAX_AUSENTE é
    removido sem login. O gate de admin só se aplica ao modo Firebase."""
    context, page, erros = nova_pagina(browser, base_url)
    page.evaluate("useFirebase = false; db = null;")

    preencher_pedido(page, "PessoaA", "MusicaA")
    id_a = page.evaluate("fila.find(p => p.nome === 'Pessoaa').id")
    page.evaluate(f"acaoMarcarAusente({id_a})")

    limite_minutos = page.evaluate("MINUTOS_MAX_AUSENTE")
    minutos_alem_do_limite = limite_minutos + 5
    page.evaluate(f"""
        fila.find(p => p.id === {id_a}).ausenteDesde = Date.now() - {minutos_alem_do_limite} * 60 * 1000;
    """)

    # Em modo local, a expiração remove o pedido sem exigir login de DJ.
    page.evaluate("atualizarUI()")
    removido_sem_login = page.evaluate(f"!fila.some(p => p.id === {id_a})")
    pendentes_apos_remocao = page.evaluate("window.__ausentesExpiradosPendentes")

    ok = removido_sem_login and pendentes_apos_remocao == 0 and not erros
    registrar("Timeout de ausente no modo local remove sem login", ok,
               f"removido_sem_login={removido_sem_login}, pendentes={pendentes_apos_remocao}, erros={erros}")
    context.close()


def test_timeout_ausente_no_firebase_exige_dj_autenticado(browser, base_url):
    """No Firebase, pedidos expirados só são removidos após autenticação do DJ;
    sem login, permanecem pendentes e nenhuma transação é iniciada."""
    context, page, erros = nova_pagina(browser, base_url)
    page.evaluate("useFirebase = false; db = null;")

    preencher_pedido(page, "PessoaFirebase", "MusicaFirebase")
    id_a = page.evaluate("fila.find(p => p.nome === 'Pessoafirebase').id")
    page.evaluate(f"acaoMarcarAusente({id_a})")

    limite_minutos = page.evaluate("MINUTOS_MAX_AUSENTE")
    minutos_alem_do_limite = limite_minutos + 5
    page.evaluate(f"""
        fila.find(p => p.id === {id_a}).ausenteDesde = Date.now() - {minutos_alem_do_limite} * 60 * 1000;
        window.__servidorFila = arrayFilaParaMapa(fila);
        window.__transacoesTimeout = 0;
        useFirebase = true;
        db = {{
            ref: function() {{
                return {{
                    transaction: function(fn, cb) {{
                        window.__transacoesTimeout++;
                        const proximo = fn(window.__servidorFila);
                        if (typeof proximo !== 'undefined') window.__servidorFila = proximo;
                        setTimeout(() => cb(null, true, {{ val: () => window.__servidorFila }}), 0);
                    }}
                }};
            }}
        }};
    """)

    # Sem login, o gate do Firebase deve impedir qualquer transação.
    page.evaluate("atualizarUI()")
    page.wait_for_timeout(50)
    ainda_na_fila_sem_login = page.evaluate(f"fila.some(p => p.id === {id_a})")
    pendentes_sem_login = page.evaluate("window.__ausentesExpiradosPendentes")
    transacoes_sem_login = page.evaluate("window.__transacoesTimeout")

    # Com login de DJ, a transação do Firebase remove o pedido expirado.
    page.evaluate("""
        ADMIN_EMAIL = 'dj-teste@example.com';
        usuarioAtual = { isAnonymous: false, email: ADMIN_EMAIL };
        atualizarUI();
    """)
    page.wait_for_timeout(100)
    removido_com_login = page.evaluate(f"!fila.some(p => p.id === {id_a})")
    transacoes_com_login = page.evaluate("window.__transacoesTimeout")

    ok = (ainda_na_fila_sem_login
          and pendentes_sem_login == 1
          and transacoes_sem_login == 0
          and removido_com_login
          and transacoes_com_login == 1
          and not erros)
    registrar("Timeout de ausente no Firebase exige DJ autenticado", ok,
               f"fila_sem_login={ainda_na_fila_sem_login}, pendentes={pendentes_sem_login}, "
               f"transacoes_sem_login={transacoes_sem_login}, removido_com_login={removido_com_login}, "
               f"transacoes_com_login={transacoes_com_login}, erros={erros}")
    context.close()


def test_nao_apareceu_devolve_a_fila_e_desfaz_contagem(browser, base_url):
    """"Não Apareceu" (no card "Cantando Agora") precisa cobrir o caso em que
    o DJ já chamou a pessoa (acaoProximo tirou o pedido de "fila" e criou
    apresentacaoAtual) mas ela nunca apareceu pra cantar — diferente de
    "Marcar Ausente", que só existe pra pedidos ainda dentro de "fila".
    Além de devolver o pedido pra fila como ausente, precisa desfazer o
    incremento de vezesCantadas que acaoProximo já tinha aplicado na hora da
    chamada, senão a pessoa fica injustamente penalizada na próxima vez de
    verdade."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "PessoaA", "MusicaA")
    id_a = page.evaluate("fila.find(p => p.nome === 'Pessoaa').id")
    key = page.evaluate(f"obterChaveContagemCantor(fila.find(p => p.id === {id_a}))")

    vezes_cantadas_antes = page.evaluate("fila.find(p => p.id === " + str(id_a) + ").vezesCantadas")
    page.evaluate(f"acaoProximo({id_a})")

    # contagemCantores é a fonte de verdade pra "vezes cantadas" (ver
    # acaoProximo) — apresentacaoAtual.vezesCantadas fica com o valor de
    # ANTES da chamada, já que o snapshot (...pedido) acontece antes do
    # incremento, então não serve pra checar o incremento em si.
    contagem_apos_chamada = page.evaluate(f"contagemCantores[{key!r}]")
    apresentacao_setada = page.evaluate("apresentacaoAtual !== null")
    sumiu_da_fila_apos_chamada = page.evaluate("!fila.some(p => p.id === " + str(id_a) + ")")

    page.evaluate("acaoNaoApareceu()")
    page.wait_for_timeout(100)

    pedido_devolvido = page.evaluate(f"fila.find(p => p.id === {id_a})")
    contagem_apos_nao_apareceu = page.evaluate(f"contagemCantores[{key!r}]")
    apresentacao_zerada = page.evaluate("apresentacaoAtual === null")
    tem_ausente_desde = pedido_devolvido is not None and pedido_devolvido.get("ausenteDesde") is not None
    vezes_cantadas_desfeita = pedido_devolvido is not None and pedido_devolvido.get("vezesCantadas") == vezes_cantadas_antes
    secao_ausentes_visivel = page.evaluate("!document.getElementById('card-ausentes').classList.contains('hidden')")
    secao_ausentes_lista_o_pedido = page.evaluate("document.getElementById('lista-ausentes').innerText.includes('Pessoaa')")

    ok = (apresentacao_setada and sumiu_da_fila_apos_chamada
          and contagem_apos_chamada == vezes_cantadas_antes + 1
          and contagem_apos_nao_apareceu == vezes_cantadas_antes
          and pedido_devolvido is not None and apresentacao_zerada and tem_ausente_desde
          and vezes_cantadas_desfeita and secao_ausentes_visivel and secao_ausentes_lista_o_pedido
          and not erros)
    registrar("Não Apareceu devolve o pedido chamado pra fila e desfaz a contagem de vezesCantadas", ok,
               f"vezes_cantadas_antes={vezes_cantadas_antes}, contagem_apos_chamada={contagem_apos_chamada}, "
               f"contagem_apos_nao_apareceu={contagem_apos_nao_apareceu}, "
               f"pedido_devolvido={pedido_devolvido}, apresentacao_zerada={apresentacao_zerada}, "
               f"tem_ausente_desde={tem_ausente_desde}, vezes_cantadas_desfeita={vezes_cantadas_desfeita}, "
               f"secao_ausentes_visivel={secao_ausentes_visivel}, secao_ausentes_lista_o_pedido={secao_ausentes_lista_o_pedido}")
    context.close()


def test_suspeita_nao_apareceu_duas_vezes_seguidas_mantem_contagem_consistente(browser, base_url):
    """[Combinação: acaoProximo() ~linha 3191 + acaoNaoApareceu() ~linha 3244
    + acaoVoltouAusencia() ~linha 3587, aplicadas duas vezes seguidas pra
    mesma pessoa] Suspeita: será que dois ciclos de "chamar -> não apareceu"
    seguidos pra mesma pessoa (chamada, marcada ausente, volta, chamada de
    novo, marcada ausente de novo) desalinham contagemCantores[key] em
    relação a vezesCantadas dos pedidos dela que continuam na fila — ou pior,
    deixam contagemCantores[key] negativo? Diferente dos testes acima, aqui
    NÃO se sabe de antemão qual dos dois lados é o comportamento real: o
    teste computa o estado final de verdade e reporta os dois valores.
    ok=True == a suspeita É real (achou inconsistência/negativo — bug
    confirmado); ok=False == contagemCantores e vezesCantadas de TODOS os
    pedidos dela na fila continuam batendo (sistema já se comporta bem,
    falsa suspeita).

    INVESTIGADO A FUNDO (ver PR do bug 2): nesse cenário de UM SÓ cliente
    (modo local, sem Firebase, que é como esse teste sempre roda), a suspeita
    É falsa — contagemCantores[key] e vezesCantadas nunca desalinham, porque
    só existe uma "apresentacaoAtual" por vez e cada incremento/decremento
    ressincroniza todos os pedidos daquela pessoa ainda na fila. O bug REAL
    (item 5 de mapa-regras-fila.md) só aparece com MÚLTIPLAS abas/dispositivos
    de admin abertos ao mesmo tempo contra o Firebase de verdade: duas
    escritas concorrentes (fila/contagem/apresentacaoAtual) podiam se
    sobrescrever, já que cada ação local lia o estado JÁ desatualizado e
    gravava tudo de uma vez com .update(). Esse caso não dá pra reproduzir
    aqui (a suíte roda sem Firebase de propósito, ver docstring do arquivo) —
    foi corrigido convertendo acaoProximo/acaoNaoApareceu (e as outras ações
    do admin que mexem em fila/contagem/dispositivosBloqueados/manualFechada)
    pra usar db.ref(...).transaction() por path no modo Firebase, mesmo padrão
    já usado em cancelarMeuPedido/adicionarPedido. O modo local (testado aqui)
    ficou propositalmente idêntico ao de antes."""
    context, page, erros = nova_pagina(browser, base_url, bar="TESTE")

    # PessoaX tem 2 pedidos na fila (mesmo deviceId) — estressa o forEach de
    # acaoProximo/acaoNaoApareceu que atualiza vezesCantadas de TODOS os
    # pedidos dela ainda em "fila", não só do que foi chamado.
    preencher_pedido(page, "PessoaX", "MusicaX1")
    preencher_pedido(page, "PessoaX", "MusicaX2")
    id1 = page.evaluate("fila.find(p => p.musica === 'MusicaX1').id")
    key_contagem = page.evaluate(
        f"obterChaveContagemCantor(fila.find(p => p.id === {id1}))"
    )
    key_identidade = page.evaluate(
        f"obterChaveAntiSequencia(fila.find(p => p.id === {id1}))"
    )

    # Ciclo 1: chamada -> não apareceu -> volta da ausência.
    page.evaluate(f"acaoProximo({id1})")
    page.wait_for_timeout(100)
    page.evaluate("acaoNaoApareceu()")
    page.wait_for_timeout(100)
    page.evaluate(f"acaoVoltouAusencia({id1})")
    page.wait_for_timeout(100)

    # Ciclo 2: chamada -> não apareceu, de novo, pra mesma pessoa.
    page.evaluate(f"acaoProximo({id1})")
    page.wait_for_timeout(100)
    page.evaluate("acaoNaoApareceu()")
    page.wait_for_timeout(100)

    contagem_final = page.evaluate(f"contagemCantores[{key_contagem!r}]")
    pedidos_dela = page.evaluate(
        f"fila.filter(p => obterChaveAntiSequencia(p) === {key_identidade!r})"
    )
    vezes_cantadas_dela = [p["vezesCantadas"] for p in pedidos_dela]

    contagem_nao_negativa = contagem_final is not None and contagem_final >= 0
    alinhado = bool(pedidos_dela) and all(
        valor == contagem_final for valor in vezes_cantadas_dela
    )

    ok = contagem_nao_negativa and alinhado and not erros
    registrar("Dois 'Não Apareceu' seguidos mantêm a contagem consistente no modo local", ok,
               f"contagem_final={contagem_final}, vezes_cantadas_dela={vezes_cantadas_dela}, "
               f"pedidos_dela={pedidos_dela}, contagem_nao_negativa={contagem_nao_negativa}, alinhado={alinhado}")
    context.close()


def test_contagem_nome_mesa_e_identidade_anti_sequencia_sao_separadas(browser, base_url):
    """A chave de contagem é por nome completo + mesa; a anti-sequência segue
    pela identidade do navegador. Trocar nome E mesa no MESMO aparelho gera
    outra chave de contagem, mas herda o que o aparelho já cantou (a brecha
    de "mudar de mesa pra furar a fila")."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "PessoaOriginal", "Musica1", mesa="1")
    pedido1 = page.evaluate("fila[0]")
    key_contagem_1 = page.evaluate("obterChaveContagemCantor(fila[0])")
    key_anti_1 = page.evaluate("obterChaveAntiSequencia(fila[0])")
    id1 = pedido1["id"]
    page.evaluate(f"acaoProximo({id1})")
    page.evaluate("acaoFinalizarApresentacao()")
    page.wait_for_timeout(100)

    preencher_pedido(page, "NomeTotalmenteDiferente", "Musica2", mesa="99")
    pedido2 = page.evaluate("fila.find(p => p.musica === 'Musica2')")
    key_contagem_2 = page.evaluate(
        "obterChaveContagemCantor(fila.find(p => p.musica === 'Musica2'))"
    )
    key_anti_2 = page.evaluate(
        "obterChaveAntiSequencia(fila.find(p => p.musica === 'Musica2'))"
    )
    device_id_bate = pedido2 is not None and pedido2["deviceId"] == page.evaluate("DEVICE_ID")

    ok = (pedido2 is not None and pedido2["vezesCantadas"] == 1
          and device_id_bate and key_contagem_1 != key_contagem_2
          and key_anti_1 == key_anti_2 and not erros)
    registrar("Mesmo aparelho em outra mesa herda a contagem; anti-sequência segue por deviceId", ok,
               f"vezesCantadas={pedido2 and pedido2.get('vezesCantadas')}, "
               f"contagem_keys_diferentes={key_contagem_1 != key_contagem_2}, "
               f"anti_sequencia_igual={key_anti_1 == key_anti_2}, device_id_bate={device_id_bate}")
    context.close()


def test_contagem_nome_completo_e_mesa_normalizada(browser, base_url):
    """Nome completo sem acento/caixa/espaço extra e mesa sem zero à esquerda
    ("Mesa 05" = "05" = "5"); "Ana Paula" e "Ana Beatriz" em aparelhos
    diferentes são pessoas diferentes."""
    context, page, erros = nova_pagina(browser, base_url)
    r = page.evaluate("""(() => {
        const c = {'pessoa:jose da silva@mesa5': 2, 'pessoa:ana paula@mesa3': 3};
        return {
            mesas: ['Mesa 05', '05', '5', ' mesa 5 '].map(m => contagemDoPedido(c, {nome: 'José  da Silva', mesa: m, deviceId: 'x'})),
            caixa: contagemDoPedido(c, {nome: 'JOSÉ DA SILVA', mesa: '5', deviceId: 'y'}),
            outraAna: contagemDoPedido(c, {nome: 'Ana Beatriz', mesa: '3', deviceId: 'z'}),
            mesmaAna: contagemDoPedido(c, {nome: 'ana paula', mesa: 'Mesa 3', deviceId: 'w'}),
            chave: obterChaveContagemCantor({nome: 'José  da Silva', mesa: 'Mesa 05'}),
            legado: contagemDoPedido(normalizarContagemCantores({'nome:ana@mesa05': 2}), {nome: 'Ana Paula', mesa: '5', deviceId: 'k'})
        };
    })()""")
    ok = (r["mesas"] == [2, 2, 2, 2] and r["caixa"] == 2 and r["outraAna"] == 0
          and r["mesmaAna"] == 3 and r["chave"] == "pessoa:jose da silva@mesa5"
          and r["legado"] == 2 and not erros)
    registrar("Contagem usa nome completo normalizado + mesa normalizada (e lê a chave antiga da noite)", ok,
               f"r={r}, erros={erros}")
    context.close()


def test_contagem_dupla_nao_vira_pessoa_nova(browser, base_url):
    """Pedir em dupla com outro parceiro não zera ninguém: o pedido herda a
    maior contagem dos integrantes e, ao cantar, cada um ganha +1. O
    "não apareceu" desfaz exatamente isso."""
    context, page, erros = nova_pagina(browser, base_url)
    r = page.evaluate("""(() => {
        const c0 = {'pessoa:ana@mesa5': 2};
        const dupla = {nome: 'Carla e Ana', mesa: '5', deviceId: 'dev-carla'};
        const antes = contagemDoPedido(c0, dupla);
        const c1 = aplicarApresentacaoNaContagem(c0, dupla, +1);
        const desfeito = aplicarApresentacaoNaContagem(c1, dupla, -1);
        return {
            antes,
            ana: c1['pessoa:ana@mesa5'], carla: c1['pessoa:carla@mesa5'],
            anaSolo: contagemDoPedido(c1, {nome: 'Ana', mesa: '5', deviceId: 'dev-ana'}),
            outraDupla: contagemDoPedido(c1, {nome: 'Ana & Bruno', mesa: '5', deviceId: 'dev-bruno'}),
            depoisDeDesfazer: contagemDoPedido(desfeito, dupla),
            anaDepoisDeDesfazer: contagemDoPedido(desfeito, {nome: 'Ana', mesa: '5', deviceId: 'dev-ana'})
        };
    })()""")
    ok = (r["antes"] == 2 and r["ana"] == 3 and r["carla"] == 1 and r["anaSolo"] == 3
          and r["outraDupla"] == 3 and r["depoisDeDesfazer"] == 2 and r["anaDepoisDeDesfazer"] == 2
          and not erros)
    registrar("Dupla herda a maior contagem dos integrantes e cada um soma ao cantar", ok, f"r={r}, erros={erros}")
    context.close()


def test_contagem_mesmo_aparelho_troca_de_mesa_e_celular_emprestado(browser, base_url):
    """Mesmo aparelho: trocar de mesa (com qualquer nome) ou acrescentar
    sobrenome herda a contagem. Na MESMA mesa, até 2 primeiros nomes por
    celular contam separado (casal dividindo o celular); o terceiro herda.
    Outro celular não herda."""
    context, page, erros = nova_pagina(browser, base_url)
    r = page.evaluate("""(() => {
        let c = {};
        const ana = {nome: 'Ana', mesa: '5', deviceId: 'cel-1'};
        c = aplicarApresentacaoNaContagem(c, ana, +1);
        c = aplicarApresentacaoNaContagem(c, ana, +1);
        const zeca7 = {nome: 'Zeca', mesa: '7', deviceId: 'cel-1'};
        const resultado = {
            trocaMesa: contagemDoPedido(c, {nome: 'Ana', mesa: '7', deviceId: 'cel-1'}),
            trocaMesaENome: contagemDoPedido(c, zeca7),
            sobrenome: contagemDoPedido(c, {nome: 'Ana Souza', mesa: '5', deviceId: 'cel-1'}),
            amigoMesmaMesa: contagemDoPedido(c, {nome: 'Bia', mesa: '5', deviceId: 'cel-1'}),
            outroCelular: contagemDoPedido(c, {nome: 'Zeca', mesa: '7', deviceId: 'cel-2'})
        };
        // Zeca (na verdade a Ana) canta na mesa 7: a próxima já é 3, inclusive
        // se ela voltar pra mesa 5 com o nome antigo.
        c = aplicarApresentacaoNaContagem(c, zeca7, +1);
        resultado.zecaDepois = contagemDoPedido(c, zeca7);
        resultado.voltaMesa5 = contagemDoPedido(c, ana);
        // Outro celular, só na mesa 5: Ana canta 2x, Bia (2º nome) canta 1x;
        // o 3º nome no mesmo celular e mesa herda a maior contagem (2).
        let d = {};
        const ana3 = {nome: 'Ana', mesa: '5', deviceId: 'cel-3'};
        d = aplicarApresentacaoNaContagem(d, ana3, +1);
        d = aplicarApresentacaoNaContagem(d, ana3, +1);
        const bia3 = {nome: 'Bia', mesa: '5', deviceId: 'cel-3'};
        resultado.biaAntes = contagemDoPedido(d, bia3);
        d = aplicarApresentacaoNaContagem(d, bia3, +1);
        resultado.biaDepois = contagemDoPedido(d, bia3);
        resultado.terceiroNome = contagemDoPedido(d, {nome: 'Carol', mesa: '5', deviceId: 'cel-3'});
        resultado.duplaDeNovos = contagemDoPedido({'aparelho:cel-9@mesa5|ana': 2}, {nome: 'Bia e Carol', mesa: '5', deviceId: 'cel-9'});
        return resultado;
    })()""")
    ok = (r["trocaMesa"] == 2 and r["trocaMesaENome"] == 2 and r["sobrenome"] == 2
          and r["amigoMesmaMesa"] == 0 and r["outroCelular"] == 0
          and r["zecaDepois"] == 3 and r["voltaMesa5"] == 3
          and r["biaAntes"] == 0 and r["biaDepois"] == 1 and r["terceiroNome"] == 2 and r["duplaDeNovos"] == 2 and not erros)
    registrar("Mesmo aparelho: troca de mesa herda; na mesma mesa, até 2 nomes por celular, o 3º herda", ok,
               f"r={r}, erros={erros}")
    context.close()


def test_chamar_dupla_atualiza_pedidos_dos_integrantes(browser, base_url):
    """Quando o DJ chama uma dupla, os outros pedidos de cada integrante (de
    qualquer aparelho) sobem de contagem na fila, e o pódio mostra cada um."""
    context, page, erros = nova_pagina(browser, base_url)
    page.evaluate("""
        fila = [
            {id: 1, nome: 'Ana e Carla', mesa: '5', musica: 'M1', artista: 'X', deviceId: 'dev-ana',
             timestamp: Date.now() - 3000, timestampFila: Date.now() - 3000, vezesCantadas: 0, youtubeUrl: null, ausenteDesde: null},
            {id: 2, nome: 'Carla', mesa: 'Mesa 05', musica: 'M2', artista: 'X', deviceId: 'dev-carla',
             timestamp: Date.now() - 2000, timestampFila: Date.now() - 2000, vezesCantadas: 0, youtubeUrl: null, ausenteDesde: null},
            {id: 3, nome: 'Bruno', mesa: '5', musica: 'M3', artista: 'X', deviceId: 'dev-bruno',
             timestamp: Date.now() - 1000, timestampFila: Date.now() - 1000, vezesCantadas: 0, youtubeUrl: null, ausenteDesde: null}
        ];
        contagemCantores = {};
        atualizarUI();
    """)
    page.evaluate("acaoProximo(1)")
    page.wait_for_timeout(100)
    vezes = page.evaluate("Object.fromEntries(fila.map(p => [p.id, p.vezesCantadas]))")
    podio = page.evaluate("calcularDestaquesDaNoite({historico: [], fila, apresentacaoAtual, contagem: contagemCantores}).podio.map(p => p.nome)")
    page.evaluate("acaoNaoApareceu()")
    page.wait_for_timeout(100)
    vezes_desfeito = page.evaluate("Object.fromEntries(fila.map(p => [p.id, p.vezesCantadas]))")
    ok = (vezes == {"2": 1, "3": 0} and sorted(podio) == ["Ana · Mesa 5", "Carla · Mesa 5"]
          and vezes_desfeito == {"1": 0, "2": 0, "3": 0} and not erros)
    registrar("Chamar uma dupla atualiza os pedidos de cada integrante; 'não apareceu' desfaz", ok,
               f"vezes={vezes}, podio={podio}, desfeito={vezes_desfeito}, erros={erros}")
    context.close()


def test_modo_semi_automatico_chama_proximo_sozinho(browser, base_url):
    """Modo semi-automático do DJ (toggle #auto-proximo-toggle, preferência só
    deste dispositivo em localStorage, default desligado): com o modo ligado,
    finalizar uma apresentação com gente na fila deve mostrar o aviso de
    contagem regressiva e, sem cancelar, chamar o próximo sozinho ao final —
    sem precisar de um segundo clique manual do DJ em "Próximo"."""
    context, page, erros = nova_pagina(browser, base_url)

    # sanitizarNome remove dígitos; use nomes distintos só com letras.
    preencher_pedido(page, "PessoaAutoUm", "MusicaAuto1")
    preencher_pedido(page, "PessoaAutoDois", "MusicaAuto2")

    # Liga a preferência (é só isso que autoChamarProximoAtivo() olha).
    page.evaluate("localStorage.setItem(chaveLocal('auto_chamar_proximo'), '1')")

    id1 = page.evaluate("fila[0].id")
    page.evaluate(f"acaoProximo({id1})")
    page.evaluate("acaoFinalizarApresentacao()")
    page.wait_for_timeout(200)

    aviso_visivel = page.evaluate(
        "!document.getElementById('admin-auto-proximo-aviso').classList.contains('hidden')"
    )
    texto_aviso = page.evaluate("document.getElementById('admin-auto-proximo-texto').innerText")
    tem_botao_cancelar = page.evaluate("!!document.getElementById('btn-cancelar-auto-proximo')")

    # Espera a contagem regressiva terminar de verdade (sem cancelar) e confirma
    # que o próximo da fila foi chamado sozinho.
    segundos = page.evaluate("SEGUNDOS_AUTO_CHAMAR_PROXIMO")
    page.wait_for_timeout(segundos * 1000 + 500)

    apresentacao_iniciada_sozinha = page.evaluate(
        "apresentacaoAtual !== null && apresentacaoAtual.musica === 'MusicaAuto2'"
    )
    aviso_escondido_depois = page.evaluate(
        "document.getElementById('admin-auto-proximo-aviso').classList.contains('hidden')"
    )

    ok = (aviso_visivel and "Pessoaautodois" in texto_aviso and tem_botao_cancelar
          and apresentacao_iniciada_sozinha and aviso_escondido_depois and not erros)
    registrar("Modo semi-automático (ligado) chama o próximo sozinho após finalizar, com opção de cancelar", ok,
               f"aviso_visivel={aviso_visivel}, texto={texto_aviso!r}, tem_cancelar={tem_botao_cancelar}, "
               f"iniciou_sozinha={apresentacao_iniciada_sozinha}, aviso_escondido_depois={aviso_escondido_depois}, "
               f"erros={erros}")
    context.close()


def test_modo_semi_automatico_desligado_nao_chama_sozinho(browser, base_url):
    """Default é desligado — sem a preferência ligada, finalizar não deve
    mostrar aviso nem chamar ninguém sozinho (comportamento de quem não usa o
    modo semi-automático continua exatamente como era antes)."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "PessoaManual1", "MusicaManual1")
    preencher_pedido(page, "PessoaManual2", "MusicaManual2")

    toggle_ligado_por_padrao = page.evaluate("autoChamarProximoAtivo()")

    id1 = page.evaluate("fila[0].id")
    page.evaluate(f"acaoProximo({id1})")
    page.evaluate("acaoFinalizarApresentacao()")

    segundos = page.evaluate("SEGUNDOS_AUTO_CHAMAR_PROXIMO")
    page.wait_for_timeout(segundos * 1000 + 500)

    aviso_visivel = page.evaluate(
        "!document.getElementById('admin-auto-proximo-aviso').classList.contains('hidden')"
    )
    ninguem_chamado_sozinho = page.evaluate("apresentacaoAtual === null")

    ok = (not toggle_ligado_por_padrao and not aviso_visivel and ninguem_chamado_sozinho and not erros)
    registrar("Modo semi-automático desligado por padrão — finalizar continua esperando clique manual", ok,
               f"ligado_por_padrao={toggle_ligado_por_padrao}, aviso_visivel={aviso_visivel}, "
               f"ninguem_chamado_sozinho={ninguem_chamado_sozinho}")
    context.close()


def test_chamada_automatica_usa_topo_atual_da_fila_no_disparo(browser, base_url):
    """PR B: a contagem regressiva do modo semi-automático leva
    SEGUNDOS_AUTO_CHAMAR_PROXIMO segundos, e a fila pode mudar nesse meio-tempo
    (ex: uma alteração de pedidos ou contagens). A AÇÃO final
    (acaoProximo) precisa reconferir o topo da fila ATIVA no momento exato em
    que dispara — não usar quem era o topo quando a contagem começou."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("localStorage.setItem(chaveLocal('auto_chamar_proximo'), '1')")

    # Monta a fila direto (mais controle que o formulário) com 'CapturadoNoInicio'
    # no topo e inicia a contagem regressiva.
    page.evaluate("""
        fila = [
            { id: 501, nome: 'CapturadoNoInicio', mesa: null, musica: 'M1', artista: 'X',
              deviceId: 'device-1', timestamp: Date.now(), timestampFila: Date.now(),
              vezesCantadas: 0, youtubeUrl: null },
            { id: 502, nome: 'NovoTopoDepois', mesa: null, musica: 'M2', artista: 'X',
              deviceId: 'device-2', timestamp: Date.now(), timestampFila: Date.now(),
              vezesCantadas: 0, youtubeUrl: null }
        ];
        ordenarFila();
        apresentacaoAtual = null;
        agendarChamadaAutomatica();
    """)

    texto_inicial = page.evaluate("document.getElementById('admin-auto-proximo-texto').innerText")

    # Intercepta acaoProximo pra registrar com qual id ela é chamada, e simula a
    # fila mudando ANTES da contagem terminar: quem estava no topo ('id 501') sai
    # (furada por outra pessoa, ou até removida) e o segundo pedido vira o novo
    # topo. O texto na tela pode continuar citando o nome antigo — só a chamada
    # final importa.
    page.evaluate("""
        window.__acaoProximoChamadoCom = 'nao chamado';
        window.acaoProximo = function(id) { window.__acaoProximoChamadoCom = id; };
        fila = fila.filter(p => p.id !== 501);
    """)

    segundos = page.evaluate("SEGUNDOS_AUTO_CHAMAR_PROXIMO")
    page.wait_for_timeout(segundos * 1000 + 500)

    chamado_com = page.evaluate("window.__acaoProximoChamadoCom")

    ok = ("CapturadoNoInicio" in texto_inicial and chamado_com == 502 and not erros)
    registrar("Chamada automática reconfere o topo da fila no momento do disparo, não no início da contagem", ok,
               f"texto_inicial={texto_inicial!r}, chamado_com={chamado_com} (esperado 502, o NOVO topo)")
    context.close()


def test_chamada_automatica_fila_vazia_no_disparo_nao_chama_ninguem(browser, base_url):
    """PR B: se a fila ficar vazia durante a contagem (ex: a própria pessoa
    cancela o pedido), a chamada automática deve sair silenciosamente ao
    disparar — nunca chamar acaoProximo com um id inválido."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("localStorage.setItem(chaveLocal('auto_chamar_proximo'), '1')")

    page.evaluate("""
        fila = [
            { id: 601, nome: 'UnicaPessoaNaFila', mesa: null, musica: 'M1', artista: 'X',
              deviceId: 'device-1', timestamp: Date.now(), timestampFila: Date.now(),
              vezesCantadas: 0, youtubeUrl: null }
        ];
        ordenarFila();
        apresentacaoAtual = null;
        agendarChamadaAutomatica();
    """)

    # Antes da contagem terminar, a única pessoa na fila cancela o próprio pedido.
    page.evaluate("""
        window.__acaoProximoChamadoCom = 'nao chamado';
        window.acaoProximo = function(id) { window.__acaoProximoChamadoCom = id; };
        acaoRemover(601);
    """)

    segundos = page.evaluate("SEGUNDOS_AUTO_CHAMAR_PROXIMO")
    page.wait_for_timeout(segundos * 1000 + 500)

    chamado_com = page.evaluate("window.__acaoProximoChamadoCom")

    ok = (chamado_com == "nao chamado" and not erros)
    registrar("Fila vazia no momento do disparo não chama acaoProximo com id inválido", ok,
               f"chamado_com={chamado_com} (esperado 'nao chamado')")
    context.close()


def test_dois_pedidos_simultaneos_nao_se_perdem(browser, base_url):
    """Regra crítica: reproduz o bug relatado de nomes "sumindo e reaparecendo".
    Causa original era uma corrida de gravação — dois pedidos quase ao mesmo
    tempo podiam se sobrescrever, quando a fila era regravada inteira (array
    completo) a cada pedido novo.

    Fase 2 da migração de segurança (ver migracao-fila-por-pedido.md) trocou
    esse mecanismo: adicionarPedido() não usa mais .transaction() no mapa
    inteiro da fila — ele lê a fila uma vez (.once('value'), só pra checar
    crédito/bloqueio) e grava só o PRÓPRIO nó novo (fila/{pedidoId}) com
    .set(). Esse teste simula exatamente isso, com o "once" de cada pedido
    resolvendo de forma assíncrona (setTimeout) pra garantir que os dois
    pedidos realmente se sobrepõem no tempo (a leitura do segundo pode
    terminar antes da gravação do primeiro) — e confirma que, mesmo assim,
    nenhum dos dois se perde, porque cada um grava numa chave própria, sem
    disputar o mesmo nó."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        window.__servidorFila = {};
        useFirebase = true;
        db = {
            ref: function(path) {
                const matchPedido = path.match(/\\/fila\\/(.+)$/);
                if (matchPedido) {
                    const pedidoId = matchPedido[1];
                    return {
                        set: function(valor, cb) {
                            setTimeout(() => {
                                window.__servidorFila[pedidoId] = valor;
                                if (cb) cb(null);
                            }, 20);
                        }
                    };
                }
                if (path.endsWith('/fila')) {
                    return {
                        once: function() {
                            return new Promise((resolve) => {
                                setTimeout(() => resolve({ val: () => window.__servidorFila }), 10);
                            });
                        },
                        on: function(){}
                    };
                }
                return { on: function(){}, once: function(){ return Promise.resolve({val: () => null}); } };
            }
        };
    """)

    # Dispara dois pedidos "ao mesmo tempo" — sem esperar o primeiro terminar
    for nome in ["PessoaX", "PessoaY"]:
        page.evaluate(f"""
            document.getElementById('input-nome').value = '{nome}';
            document.getElementById('input-mesa').value = '1';
            document.getElementById('input-musica').value = 'Musica{nome}';
            document.getElementById('input-artista').value = 'Artista';
            adicionarPedido({{preventDefault: () => {{}}}});
        """)
    page.wait_for_timeout(300)

    fila_servidor = sorted(page.evaluate("Object.values(window.__servidorFila).map(p => p.nome)"))
    fila_local = sorted(page.evaluate("fila.map(p => p.nome)"))

    ok = fila_servidor == ["Pessoax", "Pessoay"] and fila_local == ["Pessoax", "Pessoay"] and not erros
    registrar("Dois pedidos simultâneos não se perdem (gravação direta no próprio nó, Fase 2)", ok,
               f"servidor={fila_servidor}, local={fila_local}")
    context.close()


def test_retentativa_automatica_apos_permission_denied_no_pedido(browser, base_url):
    """Hotfix de resiliência de autenticação: em produção, clientes reais
    receberam permission_denied ao enviar o primeiro pedido mesmo com
    firebase.auth().currentUser já confirmado ativo — corrida entre o SDK do
    Auth já ter resolvido a sessão no JS e a conexão websocket do Realtime
    Database ainda não estar autenticada de verdade no servidor. Este teste
    simula exatamente esse cenário (primeiro .set() falha com
    permission_denied, segundo sucede) e confirma que adicionarPedido()
    retenta sozinho e completa o pedido — usando o MESMO pedidoId nas duas
    tentativas (mesmo remontando o objeto do zero via montarNovoPedido() a
    cada retentativa, já que currentUid() pode ter mudado nesse meio tempo),
    sem criar um pedido duplicado."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        window.__servidorFila = {};
        window.__idsTentados = [];
        window.__numeroDeTentativas = 0;
        useFirebase = true;
        db = {
            ref: function(path) {
                const matchPedido = path.match(/\\/fila\\/(.+)$/);
                if (matchPedido) {
                    const pedidoId = matchPedido[1];
                    return {
                        set: function(valor, cb) {
                            window.__numeroDeTentativas++;
                            window.__idsTentados.push(pedidoId);
                            if (window.__numeroDeTentativas === 1) {
                                // Primeira tentativa: simula a corrida de autenticação
                                setTimeout(() => cb({code: 'PERMISSION_DENIED', message: 'Permission denied'}), 10);
                                return;
                            }
                            window.__servidorFila[pedidoId] = valor;
                            setTimeout(() => cb(null), 10);
                        }
                    };
                }
                if (path.endsWith('/fila')) {
                    return {
                        once: function() {
                            return new Promise((resolve) => {
                                setTimeout(() => resolve({ val: () => window.__servidorFila }), 10);
                            });
                        },
                        on: function(){}
                    };
                }
                return { on: function(){}, once: function(){ return Promise.resolve({val: () => null}); } };
            }
        };
    """)

    page.evaluate("""
        document.getElementById('input-nome').value = 'Retentativa';
        document.getElementById('input-mesa').value = '1';
        document.getElementById('input-musica').value = 'MusicaRetentativa';
        document.getElementById('input-artista').value = 'Artista';
        adicionarPedido({preventDefault: () => {}});
    """)
    page.wait_for_timeout(700)  # cobre o atraso de 300ms antes da primeira retentativa

    numero_de_tentativas = page.evaluate("window.__numeroDeTentativas")
    ids_tentados = page.evaluate("window.__idsTentados")
    nomes_servidor = page.evaluate("Object.values(window.__servidorFila).map(p => p.nome)")
    fila_local = page.evaluate("fila.map(p => p.nome)")

    ok = (numero_de_tentativas == 2
          and len(set(ids_tentados)) == 1  # mesmo pedidoId nas duas tentativas — sem duplicar
          and nomes_servidor == ["Retentativa"]
          and fila_local == ["Retentativa"]
          and not erros)
    registrar("Retentativa automática após permission_denied cria o pedido sem duplicar", ok,
              f"tentativas={numero_de_tentativas}, ids={ids_tentados}, servidor={nomes_servidor}, local={fila_local}")
    context.close()


def test_limite_de_creditos_bloqueia_sexto_pedido_com_fila_cheia(browser, base_url):
    """Teto de créditos por dispositivo: depois de LIMITE_PEDIDOS_ATIVOS_POR_DEVICE
    pedidos pendentes do mesmo device, o próximo é bloqueado — desde que haja
    gente suficiente de FORA desse device esperando (senão a fila é considerada
    "curta" e o limite é ignorado, ver o teste seguinte)."""
    context, page, erros = nova_pagina(browser, base_url)

    limite = page.evaluate("LIMITE_PEDIDOS_ATIVOS_POR_DEVICE")
    limiar_fila_curta = page.evaluate("LIMIAR_FILA_CURTA")

    # Gente de OUTROS dispositivos esperando, o suficiente pra fila não ser "curta"
    page.evaluate(f"""
        fila = Array.from({{length: {limiar_fila_curta}}}, (_, i) => ({{
            id: 9000 + i, nome: 'Outro' + i, mesa: null, musica: 'MusicaOutro' + i,
            artista: 'X', deviceId: 'outro-device-' + i,
            timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0, youtubeUrl: null
        }}));
        atualizarUI();
    """)

    for i in range(limite):
        preencher_pedido(page, "MesmoDispositivo", f"MinhaMusica{i}")
    total_antes = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")

    preencher_pedido(page, "MesmoDispositivo", "MusicaQueDeveriaSerBloqueada")
    total_depois = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")
    mensagem = page.evaluate("document.getElementById('aviso-cliente')?.textContent || ''")
    mensagem_esperada = page.evaluate("textoLimiteCreditos()")

    ok = (total_antes == limite and total_depois == limite
          and mensagem == mensagem_esperada and not erros)
    registrar(f"{limite + 1}º pedido pendente do mesmo device é bloqueado (fila não está curta)", ok,
               f"antes={total_antes}, depois={total_depois}, mensagem={mensagem!r}")
    context.close()


def test_limite_de_creditos_libera_com_fila_curta(browser, base_url):
    """Mesmo cenário do teste acima, mas sem gente de outros dispositivos
    esperando — a fila "curta" deve liberar o pedido mesmo tendo estourado o
    teto de créditos, pra não travar um cliente sozinho num bar vazio."""
    context, page, erros = nova_pagina(browser, base_url)

    limite = page.evaluate("LIMITE_PEDIDOS_ATIVOS_POR_DEVICE")

    for i in range(limite):
        preencher_pedido(page, "MesmoDispositivo", f"MinhaMusica{i}")
    total_antes = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")

    preencher_pedido(page, "MesmoDispositivo", "MusicaQueDeveriaSerLiberada")
    total_depois = page.evaluate("fila.filter(p => p.deviceId === DEVICE_ID).length")

    ok = total_antes == limite and total_depois == limite + 1 and not erros
    registrar("Limite de créditos é ignorado quando a fila está curta (não trava cliente sozinho)", ok,
               f"antes={total_antes}, depois={total_depois}")
    context.close()


def test_cancelamento_admin_libera_credito_imediatamente(browser, base_url):
    """Se o DJ/admin remove (cancela) um pedido, o crédito correspondente deve
    voltar na hora — sem esperar os MINUTOS_RECARGA_CREDITO minutos — já que a
    contagem é sempre feita consultando a fila atual, não um contador separado."""
    context, page, erros = nova_pagina(browser, base_url)

    limite = page.evaluate("LIMITE_PEDIDOS_ATIVOS_POR_DEVICE")
    limiar_fila_curta = page.evaluate("LIMIAR_FILA_CURTA")

    page.evaluate(f"""
        fila = Array.from({{length: {limiar_fila_curta}}}, (_, i) => ({{
            id: 9000 + i, nome: 'Outro' + i, mesa: null, musica: 'MusicaOutro' + i,
            artista: 'X', deviceId: 'outro-device-' + i,
            timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0, youtubeUrl: null
        }}));
        atualizarUI();
    """)

    for i in range(limite):
        preencher_pedido(page, "MesmoDispositivo", f"MinhaMusica{i}")

    # Admin cancela (remove) um dos pedidos desse dispositivo
    id_para_remover = page.evaluate("fila.find(p => p.deviceId === DEVICE_ID).id")
    page.evaluate(f"acaoRemover({id_para_remover})")
    page.wait_for_timeout(100)

    # Agora deveria caber mais um pedido desse mesmo dispositivo, sem esperar nada
    preencher_pedido(page, "MesmoDispositivo", "MusicaAposCancelamento")
    conseguiu_pedir_de_novo = page.evaluate(
        "fila.some(p => p.deviceId === DEVICE_ID && p.musica === 'MusicaAposCancelamento')")

    ok = conseguiu_pedir_de_novo and not erros
    registrar("Cancelamento pelo admin libera o crédito na hora (sem esperar a janela de recarga)", ok,
               f"conseguiu_pedir_de_novo={conseguiu_pedir_de_novo}")
    context.close()


def test_dispositivo_bloqueado_nao_consegue_adicionar_pedido(browser, base_url):
    """Ferramenta de moderação do DJ: bloquear um deviceId (acaoBloquearDispositivo,
    botão na tabela da fila) impede esse dispositivo de enviar pedidos novos pelo
    resto da noite — checado ANTES de qualquer outra regra (mesmo com a fila
    curta, que normalmente ignora o limite de créditos). A mensagem mostrada
    precisa ser diferente da de limite de créditos, sem entregar pro cliente que
    o motivo real foi um bloqueio. acaoDesbloquearDispositivo (botão "Desbloquear"
    do card "Dispositivos Bloqueados") deve reverter isso a qualquer momento."""
    context, page, erros = nova_pagina(browser, base_url)

    # Simula o DJ bloqueando este dispositivo (mesmo efeito do botão na tabela)
    page.evaluate("dispositivosBloqueados[DEVICE_ID] = true;")
    preencher_pedido(page, "PessoaBloqueada", "MusicaBloqueada")

    nao_entrou_na_fila = page.evaluate("fila.length === 0")
    mensagem_recebida = page.evaluate("document.getElementById('aviso-cliente')?.textContent || ''")
    mensagem_esperada = page.evaluate("t('dispositivo_bloqueado_alert')")
    mensagem_de_credito = page.evaluate("t('limite_creditos_alert')")

    # Desbloqueando (mesma função usada pelo botão "Desbloquear" do painel Admin),
    # o mesmo dispositivo volta a conseguir pedir normalmente
    page.evaluate("acaoDesbloquearDispositivo(DEVICE_ID)")
    preencher_pedido(page, "PessoaBloqueada", "MusicaAposDesbloqueio")
    conseguiu_apos_desbloqueio = page.evaluate("fila.some(p => p.musica === 'MusicaAposDesbloqueio')")

    ok = (nao_entrou_na_fila and mensagem_recebida == mensagem_esperada
          and mensagem_esperada != mensagem_de_credito and conseguiu_apos_desbloqueio and not erros)
    registrar("Dispositivo bloqueado pelo DJ não consegue enviar pedido (mensagem diferente da de limite de créditos)", ok,
               f"nao_entrou_na_fila={nao_entrou_na_fila}, mensagem={mensagem_recebida!r}, "
               f"mensagem_esperada={mensagem_esperada!r}, conseguiu_apos_desbloqueio={conseguiu_apos_desbloqueio}")
    context.close()


def test_indicador_creditos_nao_aparece_com_poucos_pedidos(browser, base_url):
    """O indicador visual de créditos deve ficar invisível durante o uso normal —
    só aparece perto do limite (ver LIMIAR_AVISO_CREDITO), não a cada pedido."""
    context, page, erros = nova_pagina(browser, base_url)

    limiar = page.evaluate("LIMIAR_AVISO_CREDITO")
    for i in range(limiar - 1):
        preencher_pedido(page, "MesmoDispositivo", f"Musica{i}")

    escondido = page.evaluate("document.getElementById('indicador-creditos').classList.contains('hidden')")

    ok = escondido and not erros
    registrar(f"Indicador de créditos fica escondido com menos de {limiar} pedidos ativos", ok,
               f"pedidos_feitos={limiar - 1}, escondido={escondido}")
    context.close()


def test_indicador_creditos_aparece_no_limiar(browser, base_url):
    """Ao atingir LIMIAR_AVISO_CREDITO pedidos ativos, o indicador aparece
    mostrando a contagem correta ("X de 5 pedidos usados")."""
    context, page, erros = nova_pagina(browser, base_url)

    limiar = page.evaluate("LIMIAR_AVISO_CREDITO")
    limite = page.evaluate("LIMITE_PEDIDOS_ATIVOS_POR_DEVICE")
    for i in range(limiar):
        preencher_pedido(page, "MesmoDispositivo", f"Musica{i}")

    visivel = page.evaluate("!document.getElementById('indicador-creditos').classList.contains('hidden')")
    texto = page.evaluate("document.getElementById('indicador-creditos').textContent")

    ok = visivel and str(limiar) in texto and str(limite) in texto and not erros
    registrar(f"Indicador de créditos aparece ao atingir {limiar} pedidos ativos, com contagem correta", ok,
               f"visivel={visivel}, texto='{texto}'")
    context.close()


def test_indicador_creditos_minutos_ate_liberar(browser, base_url):
    """O texto de "minutos até liberar" é calculado a partir do timestamp MAIS
    ANTIGO dentro da janela ativa: timestampMaisAntigo + MINUTOS_RECARGA_CREDITO."""
    context, page, erros = nova_pagina(browser, base_url)

    limiar = page.evaluate("LIMIAR_AVISO_CREDITO")
    minutos_recarga = page.evaluate("MINUTOS_RECARGA_CREDITO")

    for i in range(limiar):
        preencher_pedido(page, "MesmoDispositivo", f"Musica{i}")

    # Força o pedido mais antigo desse device a ter sido feito há X minutos —
    # simula a passagem do tempo sem precisar esperar de verdade
    minutos_passados = 10
    page.evaluate(f"""
        const meus = fila.filter(p => p.deviceId === DEVICE_ID);
        const maisAntigo = meus.reduce((a, b) => a.timestamp < b.timestamp ? a : b);
        maisAntigo.timestamp = Date.now() - ({minutos_passados} * 60 * 1000);
        atualizarUI();
    """)

    texto = page.evaluate("document.getElementById('indicador-creditos').textContent")
    minutos_esperados = minutos_recarga - minutos_passados

    ok = str(minutos_esperados) in texto and not erros
    registrar("Minutos até liberar é calculado a partir do pedido mais antigo da janela ativa", ok,
               f"minutos_passados={minutos_passados}, minutos_recarga={minutos_recarga}, "
               f"minutos_esperados={minutos_esperados}, texto='{texto}'")
    context.close()


def test_meus_pedidos_posicao_e_cancelamento(browser, base_url):
    """Cartão 'Seus Pedidos': mostra a posição na fila e permite cancelar (com
    confirmação inline clara — 'Sim, cancelar' / 'Manter pedido' — em vez do
    confirm() nativo do navegador, que tinha texto ambíguo: ver bug relatado
    onde o botão 'Cancelar' do alerta padrão na verdade MANTINHA o pedido)."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        fila.push({id: 111, nome: 'OutraPessoa', mesa: null, musica: 'MusicaOutra', artista: 'X', timestamp: Date.now() - 5000, vezesCantadas: 0, youtubeUrl: null});
        atualizarUI();
    """)
    escondido_antes = page.evaluate("document.getElementById('secao-meus-pedidos').classList.contains('hidden')")

    preencher_pedido(page, "EuMesmo", "MinhaMusica")
    page.wait_for_timeout(150)
    # "Seus Pedidos" agora é um <details> recolhido: abre antes de interagir,
    # como a pessoa faria tocando no título.
    page.click("#secao-meus-pedidos > summary")
    page.wait_for_timeout(100)

    visivel_depois = page.evaluate("!document.getElementById('secao-meus-pedidos').classList.contains('hidden')")
    texto = page.evaluate("document.getElementById('lista-meus-pedidos').innerText")
    regra_fila = page.evaluate("document.querySelector('[data-i18n=\"proximos_regra_fila\"]').innerText")

    meu_id = page.evaluate("fila.find(p => p.nome === 'Eumesmo').id")

    # Clica em "Cancelar" -> deve aparecer a pergunta clara, SEM remover ainda
    page.click(f"#acoes-pedido-{meu_id} button")
    page.wait_for_timeout(100)
    ainda_la_apos_primeiro_clique = page.evaluate("fila.some(p => p.nome === 'Eumesmo')")
    tem_opcao_manter = page.evaluate(f"document.getElementById('acoes-pedido-{meu_id}').innerText.includes('Manter pedido')")

    # Clica em "Sim, cancelar" -> agora sim remove
    page.click(f"#acoes-pedido-{meu_id} >> text=Sim, cancelar")
    page.wait_for_timeout(150)
    ainda_na_fila = page.evaluate("fila.some(p => p.nome === 'Eumesmo')")
    outra_pessoa_continua = page.evaluate("fila.some(p => p.nome === 'OutraPessoa')")

    regra_normalizada = " ".join(regra_fila.lower().split())
    regra_exibida = (
        "quem cantou menos vezes" in regra_normalizada
        and "75 min" in regra_normalizada
        and "ordem de chegada" in regra_normalizada
    )

    ok = (escondido_antes and visivel_depois and "MinhaMusica" in texto and "cerca de 5 min" in texto
          and regra_exibida
          and ainda_la_apos_primeiro_clique and tem_opcao_manter
          and not ainda_na_fila and outra_pessoa_continua and not erros)
    registrar("Cartão 'Seus Pedidos': cancelar pede confirmação clara antes de remover", ok,
               f"escondido_antes={escondido_antes}, visivel_depois={visivel_depois}, "
               f"estimativa_exibida={'cerca de 5 min' in texto}, regra_exibida={regra_exibida}, "
               f"opcao_manter_aparece={tem_opcao_manter}, "
               f"nao_removeu_no_1o_clique={ainda_la_apos_primeiro_clique}, "
               f"removido_apos_confirmar={not ainda_na_fila}, outra_pessoa_intacta={outra_pessoa_continua}")
    context.close()


def test_fila_continua_fechada_depois_da_meia_noite(browser, base_url):
    """Bug real: o limite era sempre "hoje às 23h", então às 00:05 o limite
    pulava pras 23h do dia seguinte e a fila reabria pra qualquer cliente.
    previsaoPassaDoHorarioLimite deve manter a fila fechada da 23h até
    HORA_REABERTURA_FILA, e aberta à tarde/noite com fila curta."""
    context, page, erros = nova_pagina(browser, base_url)
    casos = {
        "22:30 fila vazia": ([2026, 11, 3, 22, 30], 0, False),
        "22:30 fila de 20": ([2026, 11, 3, 22, 30], 20, True),
        "23:10 fila vazia": ([2026, 11, 3, 23, 10], 0, True),
        "00:05 fila vazia": ([2026, 11, 4, 0, 5], 0, True),
        "01:30 fila vazia": ([2026, 11, 4, 1, 30], 0, True),
        "11:59 fila vazia": ([2026, 11, 4, 11, 59], 0, True),
        "12:00 fila vazia": ([2026, 11, 4, 12, 0], 0, False),
        "19:00 fila de 10": ([2026, 11, 4, 19, 0], 10, False),
    }
    falhas = []
    for nome, (data, minutos_fila, esperado) in casos.items():
        resultado = page.evaluate(
            f"previsaoPassaDoHorarioLimite(new Date({','.join(map(str, data))}), {minutos_fila} * TEMPO_MEDIO_MUSICA)"
        )
        if resultado != esperado:
            falhas.append(f"{nome}: esperado {esperado}, veio {resultado}")
    context.close()
    registrar("Fila continua fechada depois da meia-noite", not falhas and not erros,
              "tudo certo" if not falhas and not erros else "; ".join(falhas + erros))


def test_historico_paginado_no_cliente(browser, base_url):
    """Página do cliente mostra só as últimas 12 músicas cantadas por padrão,
    com botão 'Ver mais' — a lista do painel do DJ continua sempre completa."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        historico = [];
        for (let i = 0; i < 20; i++) {
            historico.push({
                nome: 'Pessoa' + i, mesa: null, musica: 'Musica' + i, artista: 'X',
                horario: '20:0' + (i % 10), mediaAvaliacao: 4.5, totalVotos: 2
            });
        }
        atualizarUI();
    """)
    page.wait_for_timeout(150)

    itens_inicio = page.evaluate("document.querySelectorAll('#lista-historico-cliente > li').length")
    lista_admin_completa = page.evaluate("document.querySelectorAll('#lista-historico > li').length")

    page.click("text=Ver mais")
    page.wait_for_timeout(100)
    itens_apos_clicar = page.evaluate("document.querySelectorAll('#lista-historico-cliente > li').length")

    ok = (itens_inicio == 13 and lista_admin_completa == 20 and itens_apos_clicar == 21 and not erros)
    registrar("Histórico do cliente é paginado (12 + Ver mais); painel do DJ continua completo", ok,
               f"itens_inicio={itens_inicio}, admin_completo={lista_admin_completa}, apos_ver_mais={itens_apos_clicar}")
    context.close()


def test_resetar_noite_exige_digitar_palavra_de_confirmacao(browser, base_url):
    """resetarNoite() não usa mais o confirm() nativo do navegador (fácil de clicar
    'Ok' sem pensar numa ação irreversível) — agora abre um modal, no mesmo padrão
    visual do admin-auth-modal, que só libera o botão 'Apagar tudo' depois de
    digitar a palavra APAGAR. Deixar em branco ou digitar errado não apaga nada,
    nem pelo botão (que fica desabilitado) nem submetendo o formulário direto."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        fila = [{id: 1, nome: 'Pessoa1', mesa: null, musica: 'Musica1', artista: 'X', timestamp: Date.now(), vezesCantadas: 0, youtubeUrl: null}];
        historico = [{id: 2, deviceId: 'dev-1', nome: 'Pessoa2', mesa: null, musica: 'Musica2', artista: 'X', horario: '20:00', mediaAvaliacao: 4, totalVotos: 1}];
        contagemCantores = {'device:dev-1': 1};
        atualizarUI();
    """)

    # Abre o modal (equivalente a clicar em "LIMPAR TODOS OS DADOS DA NOITE")
    page.evaluate("resetarNoite()")
    page.wait_for_timeout(100)
    modal_visivel = page.evaluate("!document.getElementById('reset-noite-modal').classList.contains('hidden')")
    desabilitado_vazio = page.evaluate("document.getElementById('reset-noite-confirmar').disabled")

    # Deixa em branco e tenta submeter direto (ex: Enter) -> nada é apagado
    page.evaluate("document.getElementById('reset-noite-form').dispatchEvent(new Event('submit', {cancelable: true}))")
    page.wait_for_timeout(100)
    fila_intacta_apos_vazio = page.evaluate("fila.length === 1")

    # Digita errado -> botão continua desabilitado e submeter direto também não apaga
    page.fill("#reset-noite-input", "apagar")
    page.wait_for_timeout(50)
    desabilitado_errado = page.evaluate("document.getElementById('reset-noite-confirmar').disabled")
    page.evaluate("document.getElementById('reset-noite-form').dispatchEvent(new Event('submit', {cancelable: true}))")
    page.wait_for_timeout(100)
    fila_intacta_apos_errado = page.evaluate("fila.length === 1")

    # Digita certo -> botão libera e clicar de fato reseta tudo
    page.fill("#reset-noite-input", "APAGAR")
    page.wait_for_timeout(50)
    habilitado_certo = page.evaluate("!document.getElementById('reset-noite-confirmar').disabled")
    page.click("#reset-noite-confirmar")
    page.wait_for_timeout(150)

    modal_fechado_depois = page.evaluate("document.getElementById('reset-noite-modal').classList.contains('hidden')")
    fila_vazia = page.evaluate("fila.length === 0")
    historico_vazio = page.evaluate("historico.length === 0")
    contagem_vazia = page.evaluate("Object.keys(contagemCantores).length === 0")

    ok = (modal_visivel and desabilitado_vazio and fila_intacta_apos_vazio
          and desabilitado_errado and fila_intacta_apos_errado
          and habilitado_certo and modal_fechado_depois
          and fila_vazia and historico_vazio and contagem_vazia and not erros)
    registrar("Resetar noite exige digitar 'APAGAR' no modal antes de apagar os dados", ok,
               f"modal_visivel={modal_visivel}, desabilitado_vazio={desabilitado_vazio}, "
               f"intacta_apos_vazio={fila_intacta_apos_vazio}, desabilitado_errado={desabilitado_errado}, "
               f"intacta_apos_errado={fila_intacta_apos_errado}, habilitado_certo={habilitado_certo}, "
               f"modal_fechado_depois={modal_fechado_depois}, fila_vazia={fila_vazia}, "
               f"historico_vazio={historico_vazio}, contagem_vazia={contagem_vazia}")
    context.close()


def test_aviso_previo_quando_a_vez_esta_chegando(browser, base_url):
    """Com o toggle 'Avisar quando minha vez estiver chegando' ligado, o cliente
    recebe um aviso prévio quando faltam 2 pessoas antes dele (uma vez só por
    pedido) e o aviso completo quando vira o próximo. Sem o toggle, não há
    aviso prévio. A notificação do sistema passa por mostrarNotificacaoSistema
    (service worker no Android/PWA)."""
    def montar_fila(page, toggle):
        page.evaluate("""(toggle) => {
            localStorage.setItem(chaveLocal('notif_ativo'), toggle ? '1' : '0');
            window.__avisos = [];
            window.mostrarNotificacaoSistema = (titulo, corpo, tag) => window.__avisos.push({titulo, corpo, tag});
            const agora = Date.now();
            fila.length = 0;
            ['Ana', 'Bia', 'Caio'].forEach((nome, i) => fila.push({
                id: 'outro' + i, nome, mesa: String(i + 1), musica: 'Musica' + nome, artista: 'X',
                timestamp: agora - (40 - i) * 1000, vezesCantadas: 0, youtubeUrl: null
            }));
            fila.push({id: 'meu1', nome: 'Euzinho', mesa: '9', musica: 'MinhaMusica', artista: 'Y',
                timestamp: agora - 1000, vezesCantadas: 0, youtubeUrl: null});
            registrarMeuPedido('meu1');
            atualizarUI();
        }""", toggle)

    def estado(page):
        return page.evaluate("""({
            banner: !document.getElementById('minha-vez-banner').classList.contains('hidden'),
            texto: document.getElementById('minha-vez-texto').innerText,
            avisos: window.__avisos.map(a => a.titulo),
            posicao: filaAtiva().findIndex(p => p.id === 'meu1')
        })""")

    def tirar_primeiro(page):
        page.evaluate("""
            document.getElementById('minha-vez-banner').classList.add('hidden');
            fila.splice(fila.indexOf(filaAtiva()[0]), 1);
            atualizarUI();
        """)

    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    montar_fila(page, True)
    com_3_na_frente = estado(page)
    tirar_primeiro(page)
    com_2_na_frente = estado(page)
    tirar_primeiro(page)
    com_1_na_frente = estado(page)
    tirar_primeiro(page)
    proximo = estado(page)
    context.close()

    context2, page2, erros2 = nova_pagina(browser, base_url, bar="teste2")
    montar_fila(page2, False)
    tirar_primeiro(page2)
    sem_toggle = estado(page2)
    context2.close()

    ok = (com_3_na_frente["posicao"] == 3 and not com_3_na_frente["banner"] and com_3_na_frente["avisos"] == []
          and com_2_na_frente["banner"] and "2 pessoas antes de você" in com_2_na_frente["texto"]
          and len(com_2_na_frente["avisos"]) == 1 and "chegando" in com_2_na_frente["avisos"][0]
          and not com_1_na_frente["banner"] and len(com_1_na_frente["avisos"]) == 1
          and proximo["posicao"] == 0 and proximo["banner"] and "próximo a cantar" in proximo["texto"]
          and len(proximo["avisos"]) == 2
          and sem_toggle["posicao"] == 2 and not sem_toggle["banner"] and sem_toggle["avisos"] == []
          and not erros and not erros2)
    registrar("Aviso prévio quando faltam 2 pessoas (opt-in) e aviso completo ao virar o próximo", ok,
               f"3_na_frente={com_3_na_frente}, 2_na_frente={com_2_na_frente}, "
               f"1_na_frente={com_1_na_frente}, proximo={proximo}, sem_toggle={sem_toggle}, "
               f"erros={erros + erros2}")


def test_aviso_iphone_aparece_so_no_iphone(browser, base_url):
    """O aviso sobre a limitação de notificação no iPhone só aparece pra quem
    está realmente usando Safari em iPhone/iPad — não deve poluir a tela de
    quem está em qualquer outro navegador/aparelho."""
    context_iphone = novo_contexto_sem_firebase(
        browser,
        viewport={"width": 390, "height": 844},
        user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"
    )
    page_iphone = context_iphone.new_page()
    erros_iphone = []
    page_iphone.on("pageerror", lambda exc: erros_iphone.append(str(exc)))
    page_iphone.goto(f"{base_url}/{ARQUIVO_INDEX}?bar=citta")
    aguardar_tailwind(page_iphone)
    page_iphone.evaluate("localStorage.clear()")
    page_iphone.reload()
    aguardar_tailwind(page_iphone)
    page_iphone.wait_for_timeout(200)
    page_iphone.click("#notif-toggle")
    page_iphone.wait_for_timeout(100)
    aparece_no_iphone = page_iphone.evaluate("!document.getElementById('aviso-iphone').classList.contains('hidden')")
    context_iphone.close()

    context_normal, page_normal, erros_normal = nova_pagina(browser, base_url)
    page_normal.click("#notif-toggle")
    page_normal.wait_for_timeout(100)
    nao_aparece_normal = page_normal.evaluate("document.getElementById('aviso-iphone').classList.contains('hidden')")
    context_normal.close()

    ok = aparece_no_iphone and nao_aparece_normal and not erros_iphone and not erros_normal
    registrar("Aviso de limitação de notificação aparece só no iPhone/Safari", ok,
               f"aparece_no_iphone={aparece_no_iphone}, escondido_em_navegador_normal={nao_aparece_normal}")


def test_aviso_de_conexao_perdida_existe(browser, base_url):
    """O banner de 'sem conexão' existe, começa escondido, e pode ser mostrado
    (a checagem completa de conectar/desconectar de verdade precisa de Firebase
    real — isso só confirma que a peça do quebra-cabeça está no lugar certo)."""
    context, page, erros = nova_pagina(browser, base_url)
    escondido_normal = page.evaluate("document.getElementById('aviso-sem-conexao').classList.contains('hidden')")
    page.evaluate("document.getElementById('aviso-sem-conexao').classList.remove('hidden')")
    aparece_quando_forcado = page.evaluate("!document.getElementById('aviso-sem-conexao').classList.contains('hidden')")
    ok = escondido_normal and aparece_quando_forcado and not erros
    registrar("Banner de conexão perdida existe e começa escondido", ok,
               f"escondido_normal={escondido_normal}, aparece_quando_forcado={aparece_quando_forcado}")
    context.close()


def test_banner_sem_conexao_tem_tolerancia_e_avisa_reconexao(browser, base_url):
    """O banner vermelho só aparece depois de alguns segundos sem conexão (o
    ".info/connected" começa false em todo carregamento e o wifi oscila), e ao
    reconectar mostra "Conexão restabelecida" por um instante antes de sumir.
    O selo do DJ acompanha a conexão real."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    page.evaluate("aoMudarConexaoReal(false)")
    page.wait_for_timeout(500)
    escondido_logo_apos_queda = page.evaluate("document.getElementById('aviso-sem-conexao').classList.contains('hidden')")
    page.wait_for_timeout(3000)
    visivel_apos_tolerancia = page.evaluate("!document.getElementById('aviso-sem-conexao').classList.contains('hidden')")
    selo_reconectando = page.evaluate("document.getElementById('status-text').innerText")

    page.evaluate("aoMudarConexaoReal(true)")
    texto_reconectado = page.evaluate("document.getElementById('aviso-sem-conexao').innerText")
    verde = page.evaluate("document.getElementById('aviso-sem-conexao').classList.contains('bg-green-600')")
    selo_conectado = page.evaluate("document.getElementById('status-text').innerText")
    page.wait_for_timeout(3300)
    some_depois = page.evaluate("document.getElementById('aviso-sem-conexao').classList.contains('hidden')")

    # Queda curta (menor que a tolerância) não deve mostrar nada.
    page.evaluate("aoMudarConexaoReal(false)")
    page.wait_for_timeout(800)
    page.evaluate("aoMudarConexaoReal(true)")
    page.wait_for_timeout(3000)
    queda_curta_escondida = page.evaluate("document.getElementById('aviso-sem-conexao').classList.contains('hidden')")

    ok = (escondido_logo_apos_queda and visivel_apos_tolerancia and "reconectando" in selo_reconectando
          and "restabelecida" in texto_reconectado and verde and "Conectado" in selo_conectado
          and some_depois and queda_curta_escondida and not erros)
    registrar("Banner sem conexão tem tolerância, avisa reconexão e selo do DJ é honesto", ok,
               f"escondido_logo={escondido_logo_apos_queda}, visivel_apos={visivel_apos_tolerancia}, "
               f"selo_reconectando='{selo_reconectando}', texto_reconectado='{texto_reconectado}', "
               f"verde={verde}, selo_conectado='{selo_conectado}', some_depois={some_depois}, "
               f"queda_curta_escondida={queda_curta_escondida}, erros={erros}")
    context.close()


def test_reload_do_dj_fica_adiado_sem_internet(browser, base_url):
    """Voltar de segundo plano sem internet NÃO recarrega o painel do DJ (a fila
    não carregaria e a tela ficaria vazia) — o reload fica pendente até a
    internet voltar."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    page.evaluate("""() => {
        document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
        document.getElementById('admin').classList.add('active');
        window.__marcadorSemReload = true;
    }""")
    simular = """(estado) => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => estado });
        document.dispatchEvent(new Event('visibilitychange'));
    }"""
    page.evaluate(simular, "hidden")
    page.evaluate("telaFicouOcultaEm = Date.now() - 60000")  # 1 min em segundo plano
    context.set_offline(True)
    page.evaluate(simular, "visible")
    page.wait_for_timeout(300)
    nao_recarregou = page.evaluate("window.__marcadorSemReload === true")
    pendente = page.evaluate("recarregarQuandoReconectar === true")

    context.set_offline(False)
    page.wait_for_timeout(2500)
    recarregou_ao_voltar = page.evaluate("window.__marcadorSemReload !== true")

    ok = nao_recarregou and pendente and recarregou_ao_voltar and not erros
    registrar("Reload do DJ ao voltar de segundo plano fica adiado sem internet", ok,
               f"nao_recarregou={nao_recarregou}, pendente={pendente}, "
               f"recarregou_ao_voltar={recarregou_ao_voltar}, erros={erros}")
    context.close()


def test_service_worker_abre_pagina_offline_pelo_cache(browser, base_url):
    """Com o service worker ativo, recarregar a página sem internet ainda abre
    o app (do cache), mesmo com ?bar= na URL."""
    context = novo_contexto_sem_firebase(browser, service_workers="allow",
                                          viewport={"width": 480, "height": 900})
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/{ARQUIVO_INDEX}?bar=teste2")
    try:
        page.wait_for_function("navigator.serviceWorker && navigator.serviceWorker.controller !== null", timeout=10000)
        controlado = True
    except Exception:
        controlado = False

    context.set_offline(True)
    try:
        page.reload(timeout=15000)
        abriu_offline = page.evaluate("!!document.getElementById('aviso-sem-conexao') && !!document.getElementById('admin')")
    except Exception as exc:
        abriu_offline = False
        erros.append(f"reload offline falhou: {exc}")
    context.set_offline(False)

    ok = controlado and abriu_offline
    registrar("Service worker abre o app offline pelo cache (com ?bar=)", ok,
               f"controlado={controlado}, abriu_offline={abriu_offline}, erros={erros}")
    context.close()


def test_modo_escuro_alterna_e_persiste(browser, base_url):
    """O botão de modo escuro alterna a classe no <body>, muda o ícone (lua/sol),
    e a escolha continua valendo depois de recarregar a página."""
    context, page, erros = nova_pagina(browser, base_url)

    inicio_claro = not page.evaluate("document.body.classList.contains('modo-escuro')")
    page.click("#btn-toggle-tema")
    page.wait_for_timeout(100)
    ativou = page.evaluate("document.body.classList.contains('modo-escuro')")
    icone_virou_sol = page.evaluate("document.getElementById('icone-tema').className.includes('fa-sun')")

    page.reload()
    page.wait_for_timeout(300)
    persistiu = page.evaluate("document.body.classList.contains('modo-escuro')")

    ok = inicio_claro and ativou and icone_virou_sol and persistiu and not erros
    registrar("Modo escuro alterna, troca o ícone e persiste após recarregar", ok,
               f"inicio_claro={inicio_claro}, ativou={ativou}, icone_sol={icone_virou_sol}, persistiu={persistiu}")
    context.close()


def test_toggle_anuncio_voz_liga_desliga_e_persiste(browser, base_url):
    """O toggle "Anunciar por voz" do painel do DJ é uma preferência só desse
    aparelho: default desligado, liga/desliga o checkbox, e continua valendo
    depois de recarregar a página (localStorage, igual ao modo escuro)."""
    context, page, erros = nova_pagina(browser, base_url)

    default_desligado = (not page.evaluate("anuncioVozAtivo()")
                          and not page.evaluate("document.getElementById('chk-anuncio-voz').checked"))

    page.evaluate("""
        document.getElementById('chk-anuncio-voz').checked = true;
        alternarAnuncioVoz();
    """)
    ligou = page.evaluate("anuncioVozAtivo()")

    page.reload()
    page.wait_for_timeout(300)
    persistiu_estado = page.evaluate("anuncioVozAtivo()")
    persistiu_checkbox = page.evaluate("document.getElementById('chk-anuncio-voz').checked")

    page.evaluate("""
        document.getElementById('chk-anuncio-voz').checked = false;
        alternarAnuncioVoz();
    """)
    desligou_de_novo = not page.evaluate("anuncioVozAtivo()")

    ok = (default_desligado and ligou and persistiu_estado and persistiu_checkbox
          and desligou_de_novo and not erros)
    registrar("Toggle de anúncio por voz liga/desliga e persiste em localStorage", ok,
               f"default_desligado={default_desligado}, ligou={ligou}, "
               f"persistiu_estado={persistiu_estado}, persistiu_checkbox={persistiu_checkbox}, "
               f"desligou_de_novo={desligou_de_novo}")
    context.close()


def test_bip_quando_chega_pedido_com_fila_vazia(browser, base_url):
    """Painel do DJ: quando a fila ativa estava vazia e chega um pedido novo pelo
    Firebase, toca o bip (pra quem está no balcão). Não toca na primeira carga,
    nem com a fila já tendo gente, nem quando só tem ausente chegando, nem pra
    cliente, nem com o toggle desligado. O toggle persiste em localStorage."""
    context, page, erros = nova_pagina(browser, base_url)

    resultado = page.evaluate("""
        (function() {
            window.__bips = 0;
            tocarBipDJ = function() { window.__bips++; };
            let cbFila = null;
            useFirebase = true;
            db = {
                ref: function(path) {
                    return {
                        on: function(evento, cb) { if (path.endsWith('/fila')) cbFila = cb; },
                        limitToFirst: function() { return { on: function() {} }; },
                        once: function() { return Promise.resolve({ val: () => ({}) }); }
                    };
                }
            };
            ADMIN_EMAIL = 'dj-teste@example.com';
            usuarioAtual = { isAnonymous: false, email: ADMIN_EMAIL };
            sincronizarComFirebase();

            const agora = Date.now();
            const p = (id, extra) => Object.assign({ id: id, nome: 'Pessoa ' + id, mesa: '1',
                musica: 'M' + id, artista: 'A', deviceId: 'd' + id, timestamp: agora,
                timestampFila: agora, vezesCantadas: 0 }, extra || {});
            const enviar = lista => {
                const mapa = {};
                lista.forEach(x => { mapa[x.id] = x; });
                cbFila({ val: () => (lista.length ? mapa : null) });
                return window.__bips;
            };
            const r = {};
            r.defaultLigado = bipFilaVaziaAtivo() && document.getElementById('chk-bip-fila-vazia').checked;
            r.primeiraCarga = enviar([p(1)]);            // já tinha gente ao abrir: sem bip
            enviar([]);                                    // fila esvaziou
            r.chegouNaVazia = enviar([p(2)]);             // fila vazia + novo -> bip
            r.chegouComGente = enviar([p(2), p(3)]);      // já tinha gente -> sem bip novo
            enviar([]);
            r.soAusente = enviar([p(4, { ausenteDesde: agora })]);  // ausente não conta
            r.ativoComAusente = enviar([p(4, { ausenteDesde: agora }), p(5)]);  // só ausente antes -> bip

            document.getElementById('chk-bip-fila-vazia').checked = false;
            alternarBipFilaVazia();
            enviar([]);
            r.desligado = enviar([p(6)]);

            document.getElementById('chk-bip-fila-vazia').checked = true;
            alternarBipFilaVazia();
            usuarioAtual = null;
            enviar([]);
            r.cliente = enviar([p(7)]);
            return r;
        })()
    """)

    # Desligado persiste após reload
    page.evaluate("document.getElementById('chk-bip-fila-vazia').checked = false; alternarBipFilaVazia();")
    page.reload()
    page.wait_for_timeout(300)
    persistiu = (not page.evaluate("bipFilaVaziaAtivo()")
                 and not page.evaluate("document.getElementById('chk-bip-fila-vazia').checked"))

    ok = (resultado["defaultLigado"] and resultado["primeiraCarga"] == 0
          and resultado["chegouNaVazia"] == 1 and resultado["chegouComGente"] == 1
          and resultado["soAusente"] == 1 and resultado["ativoComAusente"] == 2
          and resultado["desligado"] == 2 and resultado["cliente"] == 2
          and persistiu and not erros)
    registrar("Bip no painel do DJ quando chega pedido com a fila vazia", ok,
               f"resultado={resultado}, persistiu={persistiu}, erros={erros}")
    context.close()


def test_aplausos_ao_finalizar_com_nota_5(browser, base_url):
    """Painel do DJ: ao clicar em "Finalizar Apresentação", toca aplausos só se
    a média for 5 (com pelo menos um voto). Média 4,5, sem votos, toggle
    desligado ou fora do painel do DJ: sem aplausos. O toggle persiste."""
    context, page, erros = nova_pagina(browser, base_url)

    resultado = page.evaluate("""
        (async function() {
            window.__aplausos = 0;
            tocarAplausos = function() { window.__aplausos++; };
            ADMIN_EMAIL = 'dj-teste@example.com';
            usuarioAtual = { isAnonymous: false, email: ADMIN_EMAIL };
            switchTab('admin');
            let n = 0;
            const finalizar = async (avaliacoes) => {
                n++;
                apresentacaoAtual = { id: 'ap' + n, nome: 'Pessoa ' + n, mesa: '1', musica: 'M' + n,
                    artista: 'A', deviceId: 'd' + n, timestamp: Date.now(), avaliacoes: avaliacoes };
                await acaoFinalizarApresentacao();
                return window.__aplausos;
            };
            const r = {};
            r.defaultLigado = aplausosNota5Ativo() && document.getElementById('chk-aplausos-nota5').checked;
            r.nota5 = await finalizar({ a: 5, b: 5, c: 5 });
            r.media45 = await finalizar({ a: 5, b: 4 });
            r.semVotos = await finalizar(null);
            r.umVoto5 = await finalizar({ a: 5 });

            document.getElementById('chk-aplausos-nota5').checked = false;
            alternarAplausosNota5();
            r.desligado = await finalizar({ a: 5 });

            document.getElementById('chk-aplausos-nota5').checked = true;
            alternarAplausosNota5();
            switchTab('cliente');
            r.foraDoPainel = await finalizar({ a: 5 });
            return r;
        })()
    """)

    page.evaluate("document.getElementById('chk-aplausos-nota5').checked = false; alternarAplausosNota5();")
    page.reload()
    page.wait_for_timeout(300)
    persistiu = (not page.evaluate("aplausosNota5Ativo()")
                 and not page.evaluate("document.getElementById('chk-aplausos-nota5').checked"))
    # O som de verdade (Web Audio) não pode lançar erro.
    page.evaluate("tocarAplausos()")
    page.wait_for_timeout(200)

    ok = (resultado["defaultLigado"] and resultado["nota5"] == 1
          and resultado["media45"] == 1 and resultado["semVotos"] == 1
          and resultado["umVoto5"] == 2 and resultado["desligado"] == 2
          and resultado["foraDoPainel"] == 2 and persistiu and not erros)
    registrar("Aplausos no painel do DJ ao finalizar apresentação com nota 5", ok,
               f"resultado={resultado}, persistiu={persistiu}, erros={erros}")
    context.close()


def test_acao_proximo_com_anuncio_de_voz_ligado_nao_quebra(browser, base_url):
    """Chamar o próximo (acaoProximo) com o toggle de anúncio por voz ligado não
    pode travar nem atrasar o fluxo normal (a fala é "dispara e esquece"), e
    precisa continuar funcionando normalmente mesmo em navegador sem suporte a
    speechSynthesis."""
    context, page, erros = nova_pagina(browser, base_url)

    preencher_pedido(page, "Fulano", "MusicaTeste", mesa="7")
    page.evaluate("""
        document.getElementById('chk-anuncio-voz').checked = true;
        alternarAnuncioVoz();
    """)

    suportado = page.evaluate("'speechSynthesis' in window")

    id_pedido = page.evaluate("fila[0].id")
    page.evaluate(f"acaoProximo({id_pedido})")
    page.wait_for_timeout(100)

    apresentacao_iniciou = page.evaluate("apresentacaoAtual && apresentacaoAtual.nome === 'Fulano'")
    fila_esvaziou = page.evaluate("fila.length === 0")

    # Simula um navegador sem suporte: a função tem que sair sem erro, sem alert
    disparou_alert = {"sim": False}
    page.on("dialog", lambda dialog: (disparou_alert.__setitem__("sim", True), dialog.dismiss()))
    sem_suporte_nao_quebra = page.evaluate("""
        () => {
            const original = window.speechSynthesis;
            try {
                Object.defineProperty(window, 'speechSynthesis', { value: undefined, configurable: true });
                anunciarProximoPorVoz({ nome: 'Ciclano', mesa: '3' });
                return true;
            } catch (e) {
                return false;
            } finally {
                Object.defineProperty(window, 'speechSynthesis', { value: original, configurable: true });
            }
        }
    """)

    ok = (apresentacao_iniciou and fila_esvaziou and sem_suporte_nao_quebra
          and not disparou_alert["sim"] and not erros)
    registrar("acaoProximo() com anúncio por voz ligado não quebra o fluxo", ok,
               f"suportado_neste_navegador={suportado}, apresentacao_iniciou={apresentacao_iniciou}, "
               f"fila_esvaziou={fila_esvaziou}, sem_suporte_nao_quebra={sem_suporte_nao_quebra}, "
               f"disparou_alert={disparou_alert['sim']}")
    context.close()


def test_protecao_contra_xss(browser, base_url):
    """Nome, música e mesa digitados pelo cliente entram em vários lugares via
    innerHTML (fila do DJ, próximos, já cantadas) — sem escapar, alguém poderia
    digitar HTML/JavaScript malicioso nesses campos e rodar código na tela de
    outras pessoas conectadas (XSS). Confirma que isso está bloqueado.

    Mesa usa validação de formato (só letras/números/hífen) que já barra
    qualquer caractere de HTML antes mesmo de chegar no escape — por isso o
    payload malicioso de mesa é testado separadamente (deve ser REJEITADO pela
    validação, nem chegar a ser enviado). Nome e música não têm essa restrição
    de formato (afinal um nome ou música pode ter praticamente qualquer
    caractere), então neles o que protege é o escape de HTML mesmo — é isso que
    o envio principal deste teste continua cobrindo."""
    context, page, erros = nova_pagina(browser, base_url)

    disparou = {"sim": False}
    page.on("dialog", lambda dialog: (disparou.__setitem__("sim", True), dialog.dismiss()))

    # Mesa com payload malicioso -> a validação de formato deve rejeitar,
    # impedindo o envio do formulário inteiro
    if page.is_visible("#btn-nao-e-voce"):
        page.click("#btn-nao-e-voce")
    page.fill("#input-nome", "Pessoa Teste")
    page.fill("#input-mesa", '"><svg onload=alert(3)>')
    page.fill("#input-musica", "Musica Teste")
    page.fill("#input-artista", "X")
    page.click("#btn-enviar")
    page.wait_for_timeout(150)
    mesa_invalida_bloqueou_envio = page.evaluate("fila.length === 0")
    mesa_mostra_erro = page.evaluate("!document.getElementById('erro-mesa').classList.contains('hidden')")

    # Nome e música com payload malicioso, mesa válida -> deve enviar
    # normalmente, mas o conteúdo malicioso precisa aparecer ESCAPADO na tela
    page.fill("#input-mesa", "12")
    page.fill("#input-nome", "<img src=x onerror=alert(1)>")
    page.fill("#input-musica", "<script>alert(2)</script>Musica")
    page.fill("#input-artista", "X")
    page.click("#btn-enviar")
    page.wait_for_timeout(250)

    tem_img_real = page.evaluate("document.querySelectorAll('#tabela-fila img').length > 0")
    tem_svg_real = page.evaluate("document.querySelectorAll('#tabela-fila svg').length > 0")
    texto_literal = page.evaluate(
        "document.getElementById('tabela-fila').innerText.includes('<script>alert(2)</script>Musica')"
    )

    ok = (mesa_invalida_bloqueou_envio and mesa_mostra_erro
          and not disparou["sim"] and not tem_img_real and not tem_svg_real and texto_literal and not erros)
    registrar("Nome/música/mesa maliciosos não executam código (proteção XSS)", ok,
               f"mesa_invalida_bloqueada={mesa_invalida_bloqueou_envio}, mesa_mostra_erro={mesa_mostra_erro}, "
               f"script_disparou={disparou['sim']}, tag_img_real={tem_img_real}, "
               f"tag_svg_real={tem_svg_real}, aparece_como_texto={texto_literal}")
    context.close()


def test_listeners_separados_por_pedaco(browser, base_url):
    """Em vez de um listener só no nó inteiro do bar (que reenviava fila +
    histórico + tudo mais toda vez que qualquer coisa mudasse), cada pedaço
    (fila, apresentacaoAtual, contagem, manualFechada) tem seu próprio listener
    em tempo real, e o histórico usa limitToFirst em vez de vir tudo de uma vez."""
    context, page, erros = nova_pagina(browser, base_url)

    caminhos = page.evaluate("""
        (function() {
            window.__caminhos = [];
            useFirebase = true;
            db = {
                ref: function(path) {
                    return {
                        on: function(evento, cb) { window.__caminhos.push(path); cb({ val: () => null }); },
                        limitToFirst: function(n) {
                            return { on: function(evento, cb) {
                                window.__caminhos.push(path + ' (limitToFirst ' + n + ')');
                                cb({ val: () => null });
                            }};
                        },
                        once: function() { return Promise.resolve({ val: () => ({}) }); }
                    };
                }
            };
            sincronizarComFirebase();
            return window.__caminhos;
        })()
    """)

    tem_fila_tempo_real = any(c.endswith("/fila") for c in caminhos)
    tem_apresentacao_tempo_real = any(c.endswith("/apresentacaoAtual") for c in caminhos)
    tem_contagem_tempo_real = any(c.endswith("/contagem") for c in caminhos)
    historico_com_limite = any("historico" in c and "limitToFirst" in c for c in caminhos)
    sem_listener_no_no_pai = not any(c.endswith("/karaoke") for c in caminhos)

    ok = (tem_fila_tempo_real and tem_apresentacao_tempo_real and tem_contagem_tempo_real
          and historico_com_limite and sem_listener_no_no_pai and not erros)
    registrar("Listeners separados por pedaço (fila/apresentação/contagem em tempo real; histórico limitado)", ok,
               f"caminhos={caminhos}")
    context.close()


def test_historico_completo_sob_demanda(browser, base_url):
    """O histórico completo só é baixado quando alguém realmente pede pra ver
    tudo (clica 'Ver mais') — antes disso, só os primeiros ~12 ficam carregados,
    mesmo que existam muito mais no banco."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        window.__buscouCompleto = false;
        useFirebase = true;
        const historicoCompleto20 = [];
        for (let i = 0; i < 20; i++) {
            historicoCompleto20.push({nome: 'P'+i, musica: 'M'+i, artista: 'X', horario: '20:00', mediaAvaliacao: 4, totalVotos: 1});
        }
        db = {
            ref: function(path) {
                return {
                    limitToFirst: function(n) {
                        return { on: function(evento, cb) { cb({ val: () => historicoCompleto20.slice(0, n) }); } };
                    },
                    once: function() {
                        window.__buscouCompleto = true;
                        return Promise.resolve({ val: () => historicoCompleto20 });
                    },
                    on: function(evento, cb) { cb({ val: () => path.endsWith('/historico') ? historicoCompleto20 : null }); }
                };
            }
        };
        sincronizarComFirebase();
    """)
    page.wait_for_timeout(150)

    tamanho_antes = page.evaluate("historico.length")
    buscou_antes = page.evaluate("window.__buscouCompleto")

    page.click("text=Ver mais")
    page.wait_for_timeout(200)

    tamanho_depois = page.evaluate("historico.length")
    buscou_depois = page.evaluate("window.__buscouCompleto")

    ok = (tamanho_antes <= 13 and not buscou_antes and tamanho_depois == 20 and buscou_depois and not erros)
    registrar("Histórico completo só é buscado sob demanda (clicar 'Ver mais')", ok,
               f"tamanho_antes={tamanho_antes}, buscou_antes={buscou_antes}, "
               f"tamanho_depois={tamanho_depois}, buscou_depois={buscou_depois}")
    context.close()


def test_validacao_de_formulario(browser, base_url):
    """Nome vazio, música vazia e mesa em formato inválido devem ser bloqueados
    no envio, com mensagem de erro clara — e o formulário deve aceitar
    normalmente quando os campos estão certos.

    Usa clique disparado via JS (element.click()) em vez do clique por
    coordenada do Playwright — neste ambiente de teste sem o Tailwind CDN
    carregado (ver aguardar_tailwind), o layout sem CSS de espaçamento pode
    deslocar alguns pixels quando uma mensagem de erro aparece, e o clique por
    coordenada às vezes "erra" o botão por uma fração de pixel nesse instante.
    Isso é uma instabilidade do ambiente de teste sem CSS real, não um bug do
    app — clique via JS não depende de coordenada na tela."""
    context, page, erros = nova_pagina(browser, base_url)

    def clicar_enviar():
        page.evaluate("document.getElementById('btn-enviar').click()")

    # Envio com nome e música vazios -> bloqueado, com erro visível
    page.fill("#input-nome", "")
    page.fill("#input-musica", "")
    page.fill("#input-artista", "X")
    clicar_enviar()
    page.wait_for_timeout(150)
    bloqueado_por_campos_vazios = page.evaluate("fila.length === 0")
    erro_nome_visivel = page.evaluate("!document.getElementById('erro-nome').classList.contains('hidden')")
    erro_musica_visivel = page.evaluate("!document.getElementById('erro-musica').classList.contains('hidden')")

    # Mesa com formato inválido (símbolos não permitidos) -> bloqueado
    page.fill("#input-nome", "Pessoa")
    page.fill("#input-mesa", "mesa@123!")
    page.fill("#input-musica", "Musica")
    clicar_enviar()
    page.wait_for_timeout(150)
    bloqueado_por_mesa_invalida = page.evaluate("fila.length === 0")

    # Tudo certo -> envia normalmente
    page.fill("#input-mesa", "12")
    clicar_enviar()
    page.wait_for_timeout(150)
    enviou_com_dados_validos = page.evaluate("fila.length === 1")

    ok = (bloqueado_por_campos_vazios and erro_nome_visivel and erro_musica_visivel
          and bloqueado_por_mesa_invalida and enviou_com_dados_validos and not erros)
    registrar("Formulário valida nome/música/mesa antes de enviar", ok,
               f"bloqueado_campos_vazios={bloqueado_por_campos_vazios}, erro_nome_visivel={erro_nome_visivel}, "
               f"erro_musica_visivel={erro_musica_visivel}, bloqueado_mesa_invalida={bloqueado_por_mesa_invalida}, "
               f"enviou_valido={enviou_com_dados_validos}")
    context.close()


def test_link_colado_no_campo_musica_e_bloqueado(browser, base_url):
    """Gente às vezes cola o link do YouTube direto no campo "Nome da Música"
    em vez de usar o botão "Buscar no YouTube". As regras do Firebase já
    rejeitam isso (database.rules.json, campo "musica"), mas antes dessa
    mudança o resultado era o erro genérico de permission_denied — agora o
    front-end bloqueia ANTES de tentar enviar, com uma mensagem explicando o
    motivo. Confere pt e en, e que música com nome normal não vira falso
    positivo."""
    context, page, erros = nova_pagina(browser, base_url)

    def clicar_enviar():
        page.evaluate("document.getElementById('btn-enviar').click()")

    page.fill("#input-nome", "Pessoa")
    page.fill("#input-mesa", "12")
    page.fill("#input-artista", "X")

    # Link colado (sem espaço) -> bloqueado no front-end, mensagem certa, nada na fila
    page.fill("#input-musica", "https://youtube.com/watch?v=abc123")
    clicar_enviar()
    page.wait_for_timeout(150)
    bloqueado_pt = page.evaluate("fila.length === 0")
    mensagem_pt = page.evaluate("document.getElementById('erro-musica').innerText")
    esperado_pt = page.evaluate("t('erro_musica_link')")

    # Link com espaço na frente (" https://...") -> trim() ainda pega o caso
    page.fill("#input-musica", "   https://youtu.be/xyz789")
    clicar_enviar()
    page.wait_for_timeout(150)
    bloqueado_com_espaco = page.evaluate("fila.length === 0")

    # Nome de música normal -> continua funcionando (sem falso positivo)
    page.fill("#input-musica", "Evidências")
    clicar_enviar()
    page.wait_for_timeout(150)
    enviou_nome_normal = page.evaluate("fila.length === 1")

    # Troca pro inglês e repete a checagem do link
    page.evaluate("aplicarIdioma('en')")
    page.fill("#input-musica", "https://youtube.com/watch?v=abc123")
    clicar_enviar()
    page.wait_for_timeout(150)
    bloqueado_en = page.evaluate("fila.length === 1")  # continua 1 (não deixou enviar de novo)
    mensagem_en = page.evaluate("document.getElementById('erro-musica').innerText")
    esperado_en = page.evaluate("t('erro_musica_link')")

    ok = (bloqueado_pt and mensagem_pt == esperado_pt and bloqueado_com_espaco
          and enviou_nome_normal and bloqueado_en and mensagem_en == esperado_en
          and mensagem_pt != mensagem_en and not erros)
    registrar("Link colado no campo música é bloqueado no envio (pt/en), sem falso positivo em nome normal", ok,
               f"bloqueado_pt={bloqueado_pt}, mensagem_pt={mensagem_pt!r}, bloqueado_com_espaco={bloqueado_com_espaco}, "
               f"enviou_nome_normal={enviou_nome_normal}, bloqueado_en={bloqueado_en}, mensagem_en={mensagem_en!r}, "
               f"erros JS={erros}")
    context.close()


def test_acessibilidade_basica(browser, base_url):
    """Labels associados aos campos (via for/id), ícones decorativos marcados
    como aria-hidden, e áreas dinâmicas com aria-live — checagens estruturais
    básicas de acessibilidade."""
    context, page, erros = nova_pagina(browser, base_url)

    labels_associados = page.evaluate("""
        () => {
            const campos = ['input-nome', 'input-mesa', 'input-musica', 'input-artista'];
            return campos.every(id => document.querySelector(`label[for="${id}"]`) !== null);
        }
    """)
    tem_icones_aria_hidden = page.evaluate("document.querySelectorAll('i[aria-hidden=\"true\"]').length > 0")
    feedback_tem_aria_live = page.evaluate("document.getElementById('feedback-sucesso').getAttribute('aria-live') === 'polite'")
    abas_tem_role_tabpanel = page.evaluate("""
        document.getElementById('cliente').getAttribute('role') === 'tabpanel' &&
        document.getElementById('admin').getAttribute('role') === 'tabpanel'
    """)

    ok = (labels_associados and tem_icones_aria_hidden and feedback_tem_aria_live
          and abas_tem_role_tabpanel and not erros)
    registrar("Estrutura básica de acessibilidade presente (labels, aria-hidden, aria-live, tabpanel)", ok,
               f"labels_associados={labels_associados}, icones_aria_hidden={tem_icones_aria_hidden}, "
               f"feedback_aria_live={feedback_tem_aria_live}, abas_tabpanel={abas_tem_role_tabpanel}")
    context.close()


def test_relatorios_da_noite(browser, base_url):
    """O painel 'Relatórios da Noite' calcula total de músicas, pessoas
    diferentes, nota média, apresentação mais bem avaliada e os rankings de
    músicas/cantores — tudo a partir do histórico e contagem já carregados,
    sem nenhuma consulta nova ao Firebase."""
    context, page, erros = nova_pagina(browser, base_url)

    # A identidade usada por contagemCantores agora é baseada em deviceId (ver
    # obterChaveIdentidade) — os registros do histórico precisam de "id" e
    # "deviceId" pra bater com as chaves de contagemCantores abaixo.
    page.evaluate("""
        historico = [
            {id: 1, deviceId: 'dev-carlos', nome: 'Carlos', mesa: '5', musica: 'Evidencias', artista: 'X', horario: '20:00', mediaAvaliacao: 4.5, totalVotos: 4},
            {id: 2, deviceId: 'dev-maria', nome: 'Maria', mesa: '3', musica: 'Numb', artista: 'Linkin Park', horario: '20:15', mediaAvaliacao: 5.0, totalVotos: 6},
            {id: 3, deviceId: 'dev-carlos', nome: 'Carlos', mesa: '5', musica: 'Evidencias', artista: 'X', horario: '20:30', mediaAvaliacao: 3.0, totalVotos: 2},
            {id: 4, deviceId: 'dev-joao', nome: 'Joao', mesa: '8', musica: 'Numb', artista: 'Linkin Park', horario: '20:45', mediaAvaliacao: null, totalVotos: 0}
        ];
        contagemCantores = {'device:dev-carlos': 2, 'device:dev-maria': 1, 'device:dev-joao': 1};
        atualizarUI();
    """)
    page.wait_for_timeout(200)

    vazio_escondido = page.evaluate("document.getElementById('relatorio-vazio').classList.contains('hidden')")
    total_musicas = page.evaluate("document.getElementById('rel-total-musicas').innerText")
    total_pessoas = page.evaluate("document.getElementById('rel-total-pessoas').innerText")
    media_geral = page.evaluate("document.getElementById('rel-media-geral').innerText")
    melhor_avaliada = page.evaluate("document.getElementById('rel-melhor-avaliada-texto').innerText")
    ranking_cantores = page.evaluate("document.getElementById('rel-ranking-cantores').innerText")

    # Reset -> relatório volta pro estado vazio
    page.evaluate("historico = []; atualizarUI();")
    page.wait_for_timeout(150)
    vazio_apos_reset = page.evaluate("!document.getElementById('relatorio-vazio').classList.contains('hidden')")

    ok = (vazio_escondido and total_musicas == "4" and total_pessoas == "3"
          and media_geral == "4.2" and "Maria" in melhor_avaliada and "Numb" in melhor_avaliada
          and "Carlos" in ranking_cantores.split("\n")[0] and vazio_apos_reset and not erros)
    registrar("Relatórios da Noite calcula totais, média e rankings corretamente", ok,
               f"total_musicas={total_musicas}, total_pessoas={total_pessoas}, media_geral={media_geral}, "
               f"melhor_avaliada='{melhor_avaliada}', 1o_ranking_cantores='{ranking_cantores.splitlines()[0] if ranking_cantores else ''}', "
               f"volta_vazio_apos_reset={vazio_apos_reset}")
    context.close()


def test_ranking_cantores_mostra_nome_de_apresentacao_nao_finalizada(browser, base_url):
    """contagemCantores é incrementado quando a apresentação COMEÇA
    (acaoProximo), mas um registro só entra em "historico" quando ela é
    FINALIZADA (acaoFinalizarApresentacao). Se alguém começou a cantar mas a
    apresentação nunca foi finalizada (ainda em andamento, ou abandonada), o
    nome não existia em historico e o ranking mostrava a chave crua tipo
    "device:56046966-...". atualizarRelatorios() agora também busca o nome
    em `fila` e em `apresentacaoAtual`, não só em `historico`."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        historico = [
            {id: 1, deviceId: 'dev-carlos', nome: 'Carlos', mesa: '5', musica: 'Evidencias', artista: 'X', horario: '20:00', mediaAvaliacao: 4.5, totalVotos: 4}
        ];
        // dev-maria: apresentação em andamento (apresentacaoAtual), nunca finalizada.
        apresentacaoAtual = {id: 2, deviceId: 'dev-maria', nome: 'Maria', mesa: '3', musica: 'Numb', artista: 'Linkin Park'};
        // dev-joao: já cantou uma vez (registrado em historico) e pediu de novo,
        // o novo pedido ainda está só na fila, não finalizado.
        fila = [
            {id: 3, deviceId: 'dev-joao', nome: 'Joao', mesa: '8', musica: 'Garota de Ipanema', artista: 'Y', timestamp: Date.now()}
        ];
        contagemCantores = {'device:dev-carlos': 1, 'device:dev-maria': 1, 'device:dev-joao': 1};
        atualizarUI();
    """)
    page.wait_for_timeout(200)

    ranking_cantores = page.evaluate("document.getElementById('rel-ranking-cantores').innerText")

    ok = ("Carlos" in ranking_cantores and "Maria" in ranking_cantores and "Joao" in ranking_cantores
          and "device:" not in ranking_cantores and not erros)
    registrar("Ranking de cantores mostra o nome mesmo sem apresentação finalizada (fila/apresentacaoAtual)", ok,
               f"ranking_cantores={ranking_cantores!r}, erros JS={erros}")
    context.close()


def test_horario_de_pico(browser, base_url):
    """O gráfico 'Pedidos por horário' agrupa os pedidos pela hora do timestamp
    e identifica corretamente qual horário teve mais movimento."""
    context, page, erros = nova_pagina(browser, base_url)

    def ts_na_hora(hora, minuto=0):
        agora = datetime.now()
        return int(agora.replace(hour=hora, minute=minuto, second=0, microsecond=0).timestamp() * 1000)

    # 20h: 2 pedidos | 21h: 5 pedidos (deve ser o pico) | 22h: 3 pedidos
    horarios = [(20, 10), (20, 20), (21, 0), (21, 15), (21, 30), (21, 45), (21, 50), (22, 0), (22, 10), (22, 20)]
    itens = ", ".join(
        f'{{nome: "P{i}", mesa: null, musica: "M{i}", artista: "X", horario: "x", '
        f'timestamp: {ts_na_hora(h, m)}, mediaAvaliacao: null, totalVotos: 0}}'
        for i, (h, m) in enumerate(horarios)
    )
    page.evaluate(f"""
        historico = [{itens}];
        contagemCantores = {{}};
        atualizarUI();
    """)
    page.wait_for_timeout(200)

    pico_visivel = page.evaluate("!document.getElementById('rel-pico-card').classList.contains('hidden')")
    texto_pico = page.evaluate("document.getElementById('rel-pico-texto').innerText")
    qtd_barras = page.evaluate("document.querySelectorAll('#rel-grafico-horas > div').length")

    ok = (pico_visivel and "21h" in texto_pico and "5 pedidos" in texto_pico and qtd_barras == 3 and not erros)
    registrar("Horário de pico identifica corretamente a hora mais movimentada", ok,
               f"pico_visivel={pico_visivel}, texto_pico='{texto_pico}', qtd_barras={qtd_barras}")
    context.close()


def test_catalogo_pagina_separada_lista_por_letra(browser, base_url):
    """O catálogo agora é uma página separada (catalogo.html), em formato de
    lista alfabética tipo agenda telefônica — agrupada por letra, com um
    índice A-Z fixo no topo pra pular direto pra uma letra."""
    context = novo_contexto_sem_firebase(browser, viewport={"width": 480, "height": 900})
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/catalogo.html?bar=citta")
    aguardar_tailwind(page)
    page.wait_for_timeout(300)

    # Tem pelo menos uma seção por letra, com cabeçalho e itens dentro
    qtd_cabecalhos = page.evaluate("document.querySelectorAll('.cabecalho-letra').length")
    tem_evidencias = page.evaluate("document.getElementById('lista-catalogo').innerText.includes('Evidências')")

    # "Evidências" começa com E — deve estar dentro da seção da letra E
    dentro_da_secao_e = page.evaluate("""
        (function() {
            const secaoE = document.getElementById('letra-E');
            if (!secaoE) return false;
            // A música fica numa <div> irmã logo depois do cabeçalho da letra
            const container = secaoE.parentElement;
            return container.innerText.includes('Evidências');
        })()
    """)

    # Índice A-Z existe, com letras que têm música clicáveis (viram link <a>)
    link_letra_e = page.evaluate("document.querySelector('#indice-letras a[href=\"#letra-E\"]') !== null")

    ok = (qtd_cabecalhos > 1 and tem_evidencias and dentro_da_secao_e and link_letra_e and not erros)
    registrar("Catálogo em página separada: lista agrupada por letra tipo agenda telefônica", ok,
               f"qtd_cabecalhos={qtd_cabecalhos}, tem_evidencias={tem_evidencias}, "
               f"dentro_da_secao_e={dentro_da_secao_e}, link_indice_e={link_letra_e}")
    context.close()


def test_catalogo_escolher_musica_preenche_index(browser, base_url):
    """Clicar numa música no catálogo leva de volta pra tela de pedidos já com
    o formulário preenchido (música + artista), via parâmetros na URL."""
    context = novo_contexto_sem_firebase(browser, viewport={"width": 480, "height": 900})
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/catalogo.html?bar=citta")
    aguardar_tailwind(page)
    page.wait_for_timeout(300)

    # Acha o índice do item "Numb" no catálogo e "clica" nele via JS. Usa
    # expect_navigation() em vez de só um wait_for_timeout fixo — escolherMusica()
    # navega via "window.location.href", e sem esperar a navegação de verdade
    # (page.evaluate retorna antes dela terminar) esse teste ficava instável em
    # ambientes mais lentos/sem internet, tentando ler o formulário no meio da
    # troca de página.
    with page.expect_navigation(timeout=30000):
        page.evaluate("""
            const indice = CATALOGO_MUSICAS.findIndex(m => m.musica === 'Numb');
            escolherMusica(indice);
        """)
    page.wait_for_load_state("domcontentloaded")
    aguardar_tailwind(page)
    page.wait_for_timeout(200)

    foi_para_index = "index.html" in page.url
    musica_preenchida = page.evaluate("document.getElementById('input-musica').value")
    artista_preenchido = page.evaluate("document.getElementById('input-artista').value")
    url_limpou_parametros = "musica=" not in page.url  # replaceState deve ter limpado

    ok = (foi_para_index and musica_preenchida == "Numb" and artista_preenchido == "Linkin Park"
          and url_limpou_parametros and not erros)
    registrar("Escolher música no catálogo preenche o formulário na volta", ok,
               f"foi_para_index={foi_para_index}, musica='{musica_preenchida}', "
               f"artista='{artista_preenchido}', url_limpa={url_limpou_parametros}, url_final={page.url}")
    context.close()


def test_voto_que_falha_avisa_a_pessoa(browser, base_url):
    """Se um voto não conseguir salvar no Firebase, a pessoa precisa saber —
    senão ela acha que votou quando na verdade não votou. O aviso deve sumir
    sozinho assim que a tela atualizar de novo normalmente."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        fila.push({id: 1, nome: 'Carlos', mesa: null, musica: 'M', artista: 'X', timestamp: Date.now(), vezesCantadas: 0, youtubeUrl: null});
        acaoProximo(1);
    """)
    page.wait_for_timeout(100)

    # Mock assíncrono (como o Firebase real) que sempre falha ao salvar
    page.evaluate("""
        useFirebase = true;
        db = { ref: () => ({ set: (valor, cb) => setTimeout(() => cb({code: 'NETWORK_ERROR', message: 'falhou'}), 50) }) };
    """)
    page.evaluate("avaliarApresentacao(5)")
    page.wait_for_timeout(200)
    texto_erro = page.evaluate("document.getElementById('avaliar-status').innerText")
    tem_estilo_erro = page.evaluate("document.getElementById('avaliar-status').classList.contains('text-red-600')")

    page.evaluate("atualizarUI()")
    page.wait_for_timeout(100)
    texto_normal = page.evaluate("document.getElementById('avaliar-status').innerText")
    ainda_tem_erro = page.evaluate("document.getElementById('avaliar-status').classList.contains('text-red-600')")

    ok = ("não foi salvo" in texto_erro and tem_estilo_erro
          and "não foi salvo" not in texto_normal and not ainda_tem_erro and not erros)
    registrar("Voto que falha ao salvar avisa a pessoa, e o aviso some no próximo ciclo normal", ok,
               f"texto_erro='{texto_erro}', tem_estilo_erro={tem_estilo_erro}, "
               f"texto_normal='{texto_normal}', ainda_tem_erro={ainda_tem_erro}")
    context.close()


def test_display_mostra_status_de_conexao_honesto(browser, base_url):
    """O status do telão usa #connection-status/#connection-label e deve
    refletir a conexão real; o teste simula os dois estados sem Firebase real."""
    context = novo_contexto_sem_firebase(
        browser,
        viewport={"width": 1280, "height": 800},
    )
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/display.html?bar=citta")
    page.wait_for_timeout(300)

    page.evaluate("setConnection(false)")
    texto_desconectado = page.evaluate("document.getElementById('connection-label').innerText")
    offline = page.evaluate("document.getElementById('connection-status').classList.contains('offline')")

    page.evaluate("setConnection(true)")
    texto_reconectado = page.evaluate("document.getElementById('connection-label').innerText")
    online = page.evaluate("!document.getElementById('connection-status').classList.contains('offline')")

    ok = ("Sem conexão" in texto_desconectado and offline
          and "Conectado" in texto_reconectado and online and not erros)
    registrar("Telão mostra status de conexão honesto (não fica fixo em 'Conectado')", ok,
               f"texto_desconectado='{texto_desconectado}', offline={offline}, "
               f"texto_reconectado='{texto_reconectado}', online={online}")
    context.close()


def test_destaques_da_noite_ranking_e_conquistas(browser, base_url):
    """Destaques da noite: pódio por contagem (nome+mesa), mais aplaudida com
    mínimo de votos e conquistas do aparelho — tudo derivado dos dados já
    carregados, sem gravar nada. Inclui PT/EN e escape de HTML."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    page.evaluate("""
        const vid = getVotanteId();
        historico = [
            {id: 11, deviceId: DEVICE_ID, nome: 'Ana', mesa: '5', musica: 'Evidencias', artista: 'X', mediaAvaliacao: 4.8, totalVotos: 5, avaliacoes: {}},
            {id: 12, deviceId: 'dev-bia', nome: 'Bia', mesa: '3', musica: 'Numb', artista: 'LP', mediaAvaliacao: 5.0, totalVotos: 1, avaliacoes: {[vid]: 5}},
            {id: 13, deviceId: 'dev-caio', nome: '<img src=x onerror=alert(1)>', mesa: '8', musica: 'Trem Bala', artista: 'Y', mediaAvaliacao: 4.2, totalVotos: 4, avaliacoes: {[vid]: 4}},
            {id: 14, deviceId: DEVICE_ID, nome: 'Ana', mesa: '5', musica: 'Asa Branca', artista: 'Z', mediaAvaliacao: 3.0, totalVotos: 2, avaliacoes: {}}
        ];
        apresentacaoAtual = {id: 15, deviceId: 'dev-bia', nome: 'Bia', mesa: '3', musica: 'Yellow', artista: 'C', avaliacoes: {[vid]: 5}};
        fila = [];
        contagemCantores = {'nome:ana@mesa5': 2, 'nome:bia@mesa3': 3, 'nome:joao+maria@mesa7': 1};
        atualizarUI();
    """)
    page.wait_for_timeout(200)
    podio = page.evaluate("document.getElementById('destaques-podio').innerText")
    aplaudida = page.evaluate("document.getElementById('destaques-aplaudida').innerText")
    conquistas = page.evaluate("""Object.fromEntries([...document.querySelectorAll('#lista-conquistas [data-conquista]')]
        .map(el => [el.dataset.conquista, el.dataset.desbloqueada === '1']))""")
    progresso = page.evaluate("document.getElementById('conquistas-progresso').innerText")
    linhas = [l for l in podio.split("\n") if l.strip()]
    xss_ok = page.evaluate("!document.querySelector('#live-destaques img')")
    ok_pt = (linhas[:2] == ["🥇", "Bia · Mesa 3"] and "Ana" in podio and "Joao & Maria" in podio
             and "Ana" in aplaudida and "4.8" in aplaudida  # Bia 5.0 tem só 1 voto
             and conquistas == {"estreia": True, "bis": True, "maratona": False, "aplaudido": True, "jurado": True}
             and "4 de 5" in progresso and xss_ok)

    # Persistência por noite: conquista não some quando o histórico sai da janela.
    page.evaluate("historico = []; apresentacaoAtual = null; atualizarUI();")
    page.wait_for_timeout(100)
    jurado_mantido = page.evaluate("document.querySelector('[data-conquista=jurado]').dataset.desbloqueada === '1'")

    page.evaluate("aplicarIdioma('en')")
    page.wait_for_timeout(100)
    titulo_en = page.evaluate("document.querySelector('#live-destaques .live-label').textContent")
    chips_en = page.evaluate("document.getElementById('lista-conquistas').innerText")
    ok_en = "highlights" in titulo_en and "Judge" in chips_en and "Debut" in chips_en
    page.evaluate("aplicarIdioma('pt')")

    # Nada no banco: a função não deve tocar em db nem em salvarNoFirebase.
    ok = ok_pt and jurado_mantido and ok_en and not erros
    registrar("Destaques da noite: pódio, mais aplaudida e conquistas (PT/EN)", ok,
              f"podio={linhas}, aplaudida={aplaudida!r}, conquistas={conquistas}, progresso={progresso!r}, "
              f"xss_ok={xss_ok}, jurado_mantido={jurado_mantido}, titulo_en={titulo_en!r}, erros={erros}")
    context.close()


def test_destaques_da_noite_modo_escuro_legivel(browser, base_url):
    """No modo escuro, conquistas e subtítulos dos destaques não podem ficar
    com texto escuro sobre fundo escuro."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    page.evaluate("""
        contagemCantores = {'nome:ana@mesa5': 1};
        historico = [{id: 1, deviceId: DEVICE_ID, nome: 'Ana', mesa: '5', musica: 'M', artista: 'A', mediaAvaliacao: 5, totalVotos: 3}];
        document.body.classList.add('modo-escuro');
        atualizarUI();
    """)
    page.wait_for_timeout(150)
    cores = page.evaluate("""(() => {
        const cor = sel => getComputedStyle(document.querySelector(sel)).color;
        return {chip: cor('.conquista:not(.conquista--bloqueada)'), sub: cor('.destaques-subtitulo')};
    })()""")
    def luminancia(rgb):
        nums = [int(x) for x in re.findall(r"\d+", rgb)[:3]]
        return sum(nums) / 3
    ok = luminancia(cores["chip"]) > 150 and luminancia(cores["sub"]) > 150 and not erros
    registrar("Destaques da noite legíveis no modo escuro", ok, f"cores={cores}, erros={erros}")
    context.close()


def test_telao_alterna_para_destaques_da_noite(browser, base_url):
    """O telão alterna o painel 'Últimas apresentações' com 'Destaques da noite'
    usando só contagem/historico que já recebe — sem mudar o layout."""
    context = novo_contexto_sem_firebase(browser, viewport={"width": 1280, "height": 800})
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/display.html?bar=teste2")
    page.wait_for_timeout(300)
    page.evaluate("""renderData({
        historico: [
            {nome: 'Ana', mesa: '5', musica: 'Evidencias', mediaAvaliacao: 4.9, totalVotos: 6},
            {nome: 'Bia', mesa: '3', musica: 'Numb', mediaAvaliacao: 5, totalVotos: 1}
        ],
        contagem: {'nome:ana@mesa5': 1, 'nome:bia@mesa3': 2, 'nome:bia@mesamesa 3': 1}
    })""")
    titulo_inicial = page.evaluate("document.getElementById('recent-history-title').textContent")
    page.evaluate("alternarPainelHistorico()")
    titulo = page.evaluate("document.getElementById('recent-history-title').textContent")
    lista = page.evaluate("document.getElementById('recent-history-list').innerText")
    page.evaluate("alternarPainelHistorico()")
    volta = page.evaluate("document.getElementById('recent-history-title').textContent")
    ok = ("Últimas" in titulo_inicial and "Destaques" in titulo and lista.index("Bia · Mesa 3 — 3x") < lista.index("Ana · Mesa 5 — 1x")
          and "Mais aplaudida: Ana" in lista and "Últimas" in volta and not erros)
    registrar("Telão alterna entre últimas apresentações e destaques da noite", ok,
              f"titulo_inicial={titulo_inicial!r}, titulo={titulo!r}, lista={lista!r}, volta={volta!r}, erros={erros}")
    context.close()


def test_telao_pisca_vermelho_ao_chamar(browser, base_url):
    """Quando o DJ chama alguém (apresentacaoAtual com id novo), o destaque
    pisca invertendo as cores: fundo vermelho/letras brancas e vice-versa. Não pisca ao abrir o telão já no meio de uma apresentação,
    nem quando o mesmo pedido chega de novo (reconexão)."""
    context = novo_contexto_sem_firebase(browser, viewport={"width": 1280, "height": 800})
    page = context.new_page()
    erros = []
    page.on("pageerror", lambda exc: erros.append(str(exc)))
    page.goto(f"{base_url}/display.html?bar=teste2")
    page.wait_for_timeout(300)
    ligado = "(()=>{const h=document.querySelector('.hero');return h.classList.contains('chamando-a')||h.classList.contains('chamando-b')})()"
    page.evaluate("renderData({apresentacaoAtual: {id: 1, nome: 'Ana', musica: 'Evidencias'}})")
    no_carregamento = page.evaluate(ligado)
    page.evaluate("renderData({apresentacaoAtual: {id: 1, nome: 'Ana', musica: 'Evidencias'}})")
    mesmo_pedido = page.evaluate(ligado)
    page.evaluate("renderData({fila: {2: {nome: 'Bia', musica: 'Numb'}}})")
    sem_atual = page.evaluate(ligado)
    page.evaluate("renderData({apresentacaoAtual: {id: 2, nome: 'Bia', musica: 'Numb'}})")
    ao_chamar = page.evaluate(ligado)
    cor = "(()=>getComputedStyle(document.getElementById('singer-name')).color+'/'+getComputedStyle(document.querySelector('.hero')).backgroundColor)()"
    cor1 = page.evaluate(cor)
    page.wait_for_timeout(550)
    cor2 = page.evaluate(cor)
    alterna = {cor1, cor2} == {"rgb(255, 255, 255)/rgb(224, 16, 42)", "rgb(224, 16, 42)/rgb(255, 255, 255)"}
    page.wait_for_timeout(6500)
    apagou = not page.evaluate(ligado)
    ok = (not no_carregamento and not mesmo_pedido and not sem_atual and ao_chamar and alterna and apagou and not erros)
    registrar("Telão pisca invertendo vermelho/branco só quando o DJ chama alguém novo", ok,
              f"no_carregamento={no_carregamento}, mesmo_pedido={mesmo_pedido}, sem_atual={sem_atual}, "
              f"ao_chamar={ao_chamar}, cores={cor1}/{cor2}, apagou={apagou}, erros={erros}")
    context.close()


def test_historico_permanente_limita_a_90_dias(browser, base_url):
    """O Histórico Permanente mostra e mantém somente os últimos 90 dias,
    conforme NOVENTA_DIAS_EM_MS e o texto do botão de estatísticas."""
    context, page, erros = nova_pagina(browser, base_url)

    page.evaluate("""
        window.__removidos = [];
        useFirebase = true;
        const agora = Date.now();
        const umAno = 365 * 24 * 60 * 60 * 1000;

        const banco = {
            'recente1': {nome: 'Carlos', mesa: '5', musica: 'Evidencias', artista: 'X', timestamp: agora - (10 * 24*60*60*1000), horario: 'x', mediaAvaliacao: 4, totalVotos: 2},
            'recente2': {nome: 'Maria', mesa: '3', musica: 'Numb', artista: 'Linkin Park', timestamp: agora - (100 * 24*60*60*1000), horario: 'x', mediaAvaliacao: 5, totalVotos: 3},
            'antigo1': {nome: 'Joao', mesa: '8', musica: 'Antiga', artista: 'Y', timestamp: agora - umAno - (10 * 24*60*60*1000), horario: 'x', mediaAvaliacao: 3, totalVotos: 1},
            'antigo2': {nome: 'Ana', mesa: '2', musica: 'MuitoAntiga', artista: 'Z', timestamp: agora - umAno - (400 * 24*60*60*1000), horario: 'x', mediaAvaliacao: 2, totalVotos: 1}
        };

        function filtrarPorTimestamp(corte, pegarMaiorOuIgual) {
            const resultado = {};
            Object.keys(banco).forEach(chave => {
                const ts = banco[chave].timestamp;
                if (pegarMaiorOuIgual ? ts >= corte : ts <= corte) resultado[chave] = banco[chave];
            });
            return resultado;
        }

        db = {
            ref: function(path) {
                return {
                    orderByChild: function(campo) {
                        return {
                            startAt: function(corte) {
                                return { once: function() { return Promise.resolve({ val: () => filtrarPorTimestamp(corte, true) }); } };
                            },
                            endAt: function(corte) {
                                return { once: function() { return Promise.resolve({ val: () => filtrarPorTimestamp(corte, false) }); } };
                            }
                        };
                    },
                    update: function(atualizacoes) {
                        Object.keys(atualizacoes).forEach(chave => {
                            if (atualizacoes[chave] === null) window.__removidos.push(chave);
                        });
                        return Promise.resolve();
                    }
                };
            }
        };

        carregarEstatisticasPermanentes();
    """)
    page.wait_for_timeout(500)

    total_musicas = page.evaluate("document.getElementById('perm-total-musicas').innerText")
    removidos = page.evaluate("window.__removidos")

    ok = (total_musicas == "1"
          and set(removidos) == {"recente2", "antigo1", "antigo2"}
          and not erros)
    registrar("Histórico permanente limita a 90 dias e limpa registros mais antigos", ok,
               f"total_musicas_exibido={total_musicas} (esperado 1), "
               f"removidos={removidos} (esperado recente2+antigo1+antigo2)")
    context.close()


def test_painel_estatisticas_do_bar(browser, base_url):
    """Painel de estatísticas (Histórico Permanente): público por noite (pedido de
    madrugada conta na noite anterior), horário de pico, dias da semana, ranking de
    artistas, filtro de período sem nova consulta e tradução para inglês."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    resultado = page.evaluate("""
        () => {
            const dia = 24 * 60 * 60 * 1000;
            // Âncora: uma quinta-feira às 21h, 3 dias atrás (ou mais, até cair numa quinta)
            const base = new Date(); base.setHours(21, 0, 0, 0);
            base.setTime(base.getTime() - 3 * dia);
            while (base.getDay() !== 4) base.setTime(base.getTime() - dia);
            const q = base.getTime();
            const h = 60 * 60 * 1000;
            const registros = [
                // Noite 1 (quinta recente): 3 pessoas, 4 músicas, uma depois da meia-noite
                {nome: 'Ana', mesa: '1', musica: 'Evidências', artista: 'Chitãozinho & Xororó', timestamp: q},
                {nome: 'Bia', mesa: '2', musica: 'evidências', artista: 'Chitãozinho & Xororó', timestamp: q + 10 * 60 * 1000},
                {nome: 'Ana', mesa: '1', musica: 'Numb', artista: 'Linkin Park', timestamp: q + 2 * h + 5 * 60 * 1000},
                {nome: 'Caio', mesa: '3', musica: 'Evidências', artista: 'chitãozinho & xororó', timestamp: q + 3 * h + 30 * 60 * 1000},
                // Noite 2 (uma semana antes, 40 dias atrás não — fica dentro de 30 dias): 1 pessoa
                {nome: 'Duda', mesa: '4', musica: 'Numb', artista: 'Linkin Park', timestamp: q - 7 * dia},
                // Noite 3: 45 dias atrás, só aparece no filtro de 90 dias
                {nome: 'Eva', mesa: '5', musica: 'Velha', artista: 'Antigo', timestamp: q - 45 * dia}
            ];
            renderizarEstatisticasPermanentes(registros);
            const txt = (id) => document.getElementById(id).innerText;
            const r90 = {
                musicas: txt('perm-total-musicas'),
                noites: txt('perm-total-noites'),
                mediaPessoas: txt('perm-media-pessoas'),
                publico: txt('perm-publico-noites'),
                horas: txt('perm-grafico-horas'),
                semana: txt('perm-grafico-semana'),
                destaques: txt('perm-pico-texto'),
                artistas: txt('perm-ranking-artistas'),
                topMusica: document.querySelector('#perm-ranking-musicas li').innerText,
                chip90: document.querySelector('.est-chip[data-periodo="90"]').getAttribute('aria-pressed')
            };
            mudarPeriodoEstatisticas(30);
            const r30 = { musicas: txt('perm-total-musicas'), noites: txt('perm-total-noites'),
                          chip30: document.querySelector('.est-chip[data-periodo="30"]').getAttribute('aria-pressed') };
            aplicarIdioma('en');
            const en = { titulo: document.querySelector('[data-i18n="est_publico_titulo"]').textContent,
                         publico: txt('perm-publico-noites') };
            aplicarIdioma('pt');
            mudarPeriodoEstatisticas(90);
            return { r90, r30, en };
        }
    """)
    r90, r30, en = resultado["r90"], resultado["r30"], resultado["en"]
    ok = (r90["musicas"] == "6" and r90["noites"] == "3"
          and "3 pessoas · 4 músicas" in r90["publico"]
          and "21h–22h" in r90["horas"]
          and "Horário mais movimentado: 21h–22h (4 pedidos" in r90["destaques"]
          and "quinta" in r90["semana"].lower() and "1 pessoa " in r90["publico"] and "1 música" in r90["publico"]
          and r90["artistas"].lower().startswith("1. chit") and "3x" in r90["artistas"]
          and r90["topMusica"].startswith("1. Evid") and r90["topMusica"].endswith("3x")
          and r90["chip90"] == "true"
          and r30["musicas"] == "5" and r30["noites"] == "2" and r30["chip30"] == "true"
          and en["titulo"] == "Audience per night" and "3 people · 4 songs" in en["publico"]
          and not erros)
    registrar("Painel de estatísticas do bar (público por noite, pico, período, EN)", ok,
              f"r90={r90}, r30={r30}, en={en}, erros={erros}")
    context.close()


def _contraste(cor1, cor2):
    """Calcula a taxa de contraste entre duas cores hex, seguindo a fórmula do
    WCAG. 4.5 é o mínimo recomendado pra texto normal ler bem."""
    def luminancia(hex_cor):
        hex_cor = hex_cor.lstrip("#")
        r, g, b = [int(hex_cor[i:i+2], 16) / 255 for i in (0, 2, 4)]
        def ajustar(c):
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = ajustar(r), ajustar(g), ajustar(b)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    l1, l2 = luminancia(cor1), luminancia(cor2)
    claro, escuro = max(l1, l2), min(l1, l2)
    return (claro + 0.05) / (escuro + 0.05)


def _rgb_para_hex(rgb_css):
    """Converte 'rgb(134, 239, 172)' pra '#86efac'."""
    numeros = [int(n) for n in rgb_css.strip("rgb()").split(",")]
    return "#{:02x}{:02x}{:02x}".format(*numeros)


def test_contraste_de_cores_no_modo_escuro(browser, base_url):
    """Vários textos coloridos (verde, amarelo, laranja, vermelho, azul) tinham
    o FUNDO escurecido no modo escuro, mas o texto continuava com a cor clara
    original — as duas cores escuras ficavam quase impossíveis de ler. Confirma
    que agora todas têm contraste acima do mínimo recomendado (4.5)."""
    context, page, erros = nova_pagina(browser, base_url)
    page.evaluate("document.body.classList.add('modo-escuro')")

    page.evaluate("""
        fila = [{id: 1, nome: 'Teste', mesa: null, musica: 'Musica', artista: 'X', timestamp: Date.now(), vezesCantadas: 0, youtubeUrl: null}];
        registrarMeuPedido(1);
        apresentacaoAtual = {id: 1, nome: 'Teste', musica: 'Musica', artista: 'X', avaliacoes: {a:5,b:5}};
        atualizarUI();
    """)
    page.wait_for_timeout(200)

    pares = page.evaluate("""
        (function() {
            function corDe(seletor, propriedade) {
                const el = document.querySelector(seletor);
                return el ? getComputedStyle(el)[propriedade] : null;
            }
            return {
                verde: [corDe('.text-green-700', 'color'), corDe('.bg-green-50', 'backgroundColor')],
                amarelo: [corDe('.text-yellow-600', 'color'), corDe('.bg-yellow-50', 'backgroundColor')]
            };
        })()
    """)

    resultados = {}
    ok_geral = True
    for nome, (cor_texto, cor_fundo) in pares.items():
        if not cor_texto or not cor_fundo:
            continue
        contraste = _contraste(_rgb_para_hex(cor_texto), _rgb_para_hex(cor_fundo))
        resultados[nome] = round(contraste, 2)
        if contraste < 4.5:
            ok_geral = False

    ok = ok_geral and len(resultados) > 0 and not erros
    registrar("Contraste de texto colorido no modo escuro está acima do mínimo (4.5)", ok,
               f"contrastes={resultados}")
    context.close()


def test_campos_do_pedido_batem_com_regras_do_firebase(browser, base_url):
    """As regras reais do Firebase (database.rules.json) travam a fila com uma
    whitelist de campos ($other: false) — se o JS gravar um campo que as regras
    não conhecem, a transação inteira é rejeitada com permission_denied, e nada
    disso aparece nos outros testes (que rodam em modo localStorage, sem as
    regras reais). Já aconteceu de verdade com o campo "youtubeUrl". Esse teste
    não abre browser: só compara estaticamente os campos que montarNovoPedido()
    grava com o schema declarado em fila/$pedidoId nas regras (desde a
    migração de array pra mapa, ver migracao-fila-por-pedido.md — "id" não
    entra nessa whitelist de propósito, porque virou a própria chave do mapa,
    não um campo dentro do objeto)."""
    conteudo = CAMINHO_INDEX.read_text(encoding="utf-8")
    regras = json.loads(CAMINHO_REGRAS.read_text(encoding="utf-8"))

    match_funcao = re.search(
        r"function montarNovoPedido\(\).*?return \{(.*?)\};",
        conteudo, re.DOTALL
    )
    linhas_sem_comentario = "\n".join(
        linha for linha in match_funcao.group(1).splitlines()
        if not linha.strip().startswith("//")
    )
    campos_do_pedido = set(re.findall(r"^\s*(\w+):", linhas_sem_comentario, re.MULTILINE))
    # "id" continua existindo no objeto em memória (usado por toda a lógica de
    # ordenação/cancelamento via p.id), mas desde a migração pra mapa
    # (arrayFilaParaMapa) NUNCA é gravado como campo dentro do pedido — vira a
    # própria chave $pedidoId. Não faz parte da whitelist de campos por isso,
    # não por descuido.
    campos_do_pedido_gravados = campos_do_pedido - {"id"}

    schema_fila = regras["rules"]["bares"]["$barId"]["karaoke"]["fila"]["$pedidoId"]
    campos_permitidos = {chave for chave in schema_fila.keys() if not chave.startswith(("$", "."))}

    campos_nao_permitidos = campos_do_pedido_gravados - campos_permitidos

    ok = bool(match_funcao) and len(campos_do_pedido) > 0 and not campos_nao_permitidos
    registrar("Campos gravados em /fila batem com a whitelist de database.rules.json", ok,
              f"gravados={sorted(campos_do_pedido)}, "
              f"permitidos={sorted(campos_permitidos)}, "
              f"fora_da_whitelist={sorted(campos_nao_permitidos)}")


# Mini-interpretador (Node.js) das expressões de database.rules.json — igual ao
# teste estático acima, isso NÃO substitui testar contra o Firebase/emulator de
# verdade (ver docstring do módulo: "regras de segurança" continuam fora do
# alcance desta suíte), mas evita que a gente só "confie" que a string da regra
# faz o que o texto da migração diz que faz. As expressões desse arquivo só
# usam um subconjunto pequeno da API de regras do Firebase (val/exists/child/
# isString/isNumber/hasChildren/matches), então dá pra simular com um mock
# fiel e rodar a EXPRESSÃO DE VERDADE (copiada do JSON, não reescrita à mão)
# com o motor de JS do Node contra cenários de dono certo/errado.
_JS_AVALIADOR_DE_REGRAS = r"""
const fs = require('fs');
const entrada = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

class Snap {
  constructor(v) { this._v = (v === undefined) ? null : v; }
  val() { return this._v; }
  exists() { return this._v !== null && this._v !== undefined; }
  child(caminho) {
    if (this._v === null || typeof this._v !== 'object') return new Snap(null);
    let cur = this._v;
    for (const parte of String(caminho).split('/')) {
      if (cur === null || typeof cur !== 'object' || !(parte in cur)) { cur = null; break; }
      cur = cur[parte];
    }
    return new Snap(cur);
  }
  isString() { return typeof this._v === 'string'; }
  isNumber() { return typeof this._v === 'number'; }
  isBoolean() { return typeof this._v === 'boolean'; }
  hasChildren(lista) {
    if (this._v === null || typeof this._v !== 'object') return false;
    if (!lista) return Object.keys(this._v).length > 0;
    return lista.every(k => this._v[k] !== undefined && this._v[k] !== null);
  }
  matches(re) { return typeof this._v === 'string' && re.test(this._v); }
}

function paraSnapOuValor(chave, valor) {
  // auth e $barId/$votanteId entram "crus" (não são RuleDataSnapshot na API
  // real do Firebase); data/newData/root entram envolvidos em Snap.
  if (['data', 'newData', 'root'].includes(chave)) return new Snap(valor);
  return valor;
}

const resultados = entrada.cenarios.map((cenario) => {
  const nomes = Object.keys(cenario.vars);
  const valores = nomes.map(n => paraSnapOuValor(n, cenario.vars[n]));
  try {
    const fn = new Function(...nomes, 'return (' + entrada.regras[cenario.regra] + ');');
    return { nome: cenario.nome, resultado: !!fn(...valores), erro: null };
  } catch (e) {
    return { nome: cenario.nome, resultado: null, erro: String(e) };
  }
});

process.stdout.write(JSON.stringify(resultados));
"""


def test_regras_de_ownership_fila_e_avaliacoes(browser, base_url):
    """Simula (via Node, sem precisar do emulator/Firebase de verdade — ver
    docstring do módulo) as expressões REAIS de database.rules.json contra
    cenários de dono certo/errado, pra confirmar que elas realmente rejeitam
    o que a migração pra ownership por auth.uid deveria rejeitar:

    a) cliente A não pode escrever num campo (ex: timestampFila) do pedido de
       B usando o pedidoId de B diretamente — só o admin ou o próprio dono
       (criadoPor == auth.uid) podem.
    b) cliente não pode gravar um voto em apresentacaoAtual/avaliacoes usando
       um $votanteId diferente do próprio auth.uid.

    c) cliente só cria pedido das 12:00 às 22:59 (Brasília), não cria com a
       fila fechada pelo DJ, não edita o próprio pedido depois de criado (só
       cancela) e não grava timestamp falso pra furar a fila.

    Também cobre os caminhos que deveriam continuar permitidos (dono
    cancelando o próprio pedido, admin editando ou criando a qualquer hora,
    criar pedido novo com criadoPor == auth.uid) e a validação de nota (1 a
    5, numérica) — pra não travar sozinho os fluxos normais."""
    if shutil.which("node") is None:
        registrar("Regras de ownership (fila/$pedidoId e avaliacoes/$votanteId) rejeitam dono errado", False,
                   "node não está disponível neste ambiente pra rodar o mini-interpretador das regras")
        return

    regras = json.loads(CAMINHO_REGRAS.read_text(encoding="utf-8"))
    schema_fila = regras["rules"]["bares"]["$barId"]["karaoke"]["fila"]["$pedidoId"]
    regra_write_fila = schema_fila[".write"]
    schema_avaliacoes = regras["rules"]["bares"]["$barId"]["karaoke"]["apresentacaoAtual"]["avaliacoes"]["$votanteId"]
    regra_write_avaliacoes = schema_avaliacoes[".write"]
    regra_validate_avaliacoes = schema_avaliacoes[".validate"]

    # auth.token sempre existe de verdade (é onde ficam as claims do token),
    # mesmo pra sessão anônima — só não tem a claim "email" nesse caso. Um
    # mock sem "token" nenhum faria "auth.token.email" quebrar em vez de dar
    # undefined (!= adminEmail), o que a regra real nunca faria.
    admin = {"uid": "admin-uid", "token": {"email": "dj@bar.com"}}
    # Admin por Google: e-mail verificado e listado em bares/{bar}/admins/{e-mail com "," no lugar de "."}.
    admin_google = {"uid": "google-uid", "token": {"email": "Dono@Gmail.com", "email_verified": True}}
    google_nao_verificado = {"uid": "google-uid-2", "token": {"email": "dono@gmail.com", "email_verified": False}}
    google_fora_da_lista = {"uid": "google-uid-3", "token": {"email": "outra@gmail.com", "email_verified": True}}
    cliente_a = {"uid": "uid-a", "token": {}}
    dono_do_pedido_b = {"uid": "uid-b", "token": {}}
    root = {"bares": {"TESTE": {"config": {"adminEmail": "dj@bar.com"}, "admins": {"dono@gmail,com": True}}}}
    root_com_palco = {"bares": {"TESTE": {"config": {"adminEmail": "dj@bar.com"}, "karaoke": {"apresentacaoAtual": {"nome": "Ana"}}}}}
    pedido_de_b = {"criadoPor": "uid-b", "nome": "Beto", "timestampFila": 1000}
    # Horários de Brasília (UTC-3) em ms UTC, como o "now" do servidor.
    AS_20H = 1796943600000    # 10/12/2026 20:00 BRT (23:00 UTC)
    AS_23H30 = 1796956200000  # 10/12/2026 23:30 BRT (11/12 02:30 UTC)
    AS_1H = 1796961600000     # 11/12/2026 01:00 BRT (04:00 UTC)

    cenarios = [
        # --- fila/$pedidoId ---
        # "now" é a hora do servidor (ms UTC). Brasil = UTC-3 sem horário de
        # verão: cliente só cria pedido das 12:00 às 22:59 de Brasília.
        ("admin_pode_editar_pedido_de_outro", "write_fila", True, {
            "auth": admin, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("dono_NAO_pode_editar_o_proprio_pedido_furar_fila", "write_fila", False, {
            "auth": dono_do_pedido_b, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 0},
        }),
        ("dono_pode_cancelar_o_proprio_pedido", "write_fila", True, {
            "auth": dono_do_pedido_b, "root": root, "$barId": "TESTE", "now": AS_23H30,
            "data": pedido_de_b, "newData": None,
        }),
        ("cliente_a_NAO_pode_cancelar_pedido_de_b", "write_fila", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b, "newData": None,
        }),
        ("cliente_a_NAO_pode_editar_pedido_de_b_usando_o_pedidoId_de_b", "write_fila", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("cliente_pode_criar_pedido_proprio_as_20h", "write_fila", True, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None,
            "newData": {"criadoPor": "uid-a", "nome": "Ana"},
        }),
        ("cliente_NAO_pode_criar_pedido_as_23h30", "write_fila", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_23H30,
            "data": None,
            "newData": {"criadoPor": "uid-a", "nome": "Ana"},
        }),
        ("cliente_NAO_pode_criar_pedido_a_1h_da_manha", "write_fila", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_1H,
            "data": None,
            "newData": {"criadoPor": "uid-a", "nome": "Ana"},
        }),
        ("admin_pode_criar_pedido_as_23h30", "write_fila", True, {
            "auth": admin, "root": root, "$barId": "TESTE", "now": AS_23H30,
            "data": None,
            "newData": {"criadoPor": "uid-a", "nome": "Ana"},
        }),
        ("admin_google_da_lista_pode_editar_pedido_de_outro", "write_fila", True, {
            "auth": admin_google, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("google_com_email_nao_verificado_NAO_vira_admin", "write_fila", False, {
            "auth": google_nao_verificado, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("google_fora_da_lista_NAO_vira_admin", "write_fila", False, {
            "auth": google_fora_da_lista, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": pedido_de_b,
            "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("cliente_NAO_pode_criar_pedido_com_fila_fechada_pelo_dj", "write_fila", False, {
            "auth": cliente_a, "$barId": "TESTE", "now": AS_20H,
            "root": {"bares": {"TESTE": {"config": {"adminEmail": "dj@bar.com"}, "karaoke": {"manualFechada": True}}}},
            "data": None,
            "newData": {"criadoPor": "uid-a", "nome": "Ana"},
        }),
        ("cliente_NAO_pode_criar_pedido_com_criadoPor_de_outro_uid", "write_fila", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None,
            "newData": {"criadoPor": "uid-b", "nome": "Ana"},
        }),
        ("sem_autenticacao_NAO_pode_escrever_na_fila", "write_fila", False, {
            "auth": None, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None,
            "newData": {"criadoPor": "uid-b", "nome": "Ana"},
        }),
        # --- fila/$pedidoId/timestampFila (mesma regra de timestamp) ---
        ("timestampFila_perto_de_now_e_aceito", "validate_ts", True, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None, "newData": AS_20H - 60000,
        }),
        ("timestampFila_antigo_pra_furar_fila_e_rejeitado", "validate_ts", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None, "newData": 0,
        }),
        ("admin_pode_gravar_timestampFila_qualquer", "validate_ts", True, {
            "auth": admin, "root": root, "$barId": "TESTE", "now": AS_20H,
            "data": None, "newData": 1000,
        }),
        ("vezesCantadas_negativo_e_rejeitado", "validate_vezes", False, {"newData": -5}),
        ("vezesCantadas_normal_e_aceito", "validate_vezes", True, {"newData": 2}),
        # --- apresentacaoAtual/avaliacoes/$votanteId ---
        ("voto_com_votanteId_igual_ao_proprio_uid_e_permitido", "write_aval", True, {
            "auth": cliente_a, "root": root_com_palco, "$barId": "TESTE", "$votanteId": "uid-a",
        }),
        ("voto_com_votanteId_de_OUTRO_uid_e_rejeitado", "write_aval", False, {
            "auth": cliente_a, "root": root_com_palco, "$barId": "TESTE", "$votanteId": "uid-b",
        }),
        ("sem_autenticacao_NAO_pode_votar", "write_aval", False, {
            "auth": None, "root": root_com_palco, "$barId": "TESTE", "$votanteId": "uid-a",
        }),
        ("voto_sem_ninguem_no_palco_e_rejeitado", "write_aval", False, {
            "auth": cliente_a, "root": root, "$barId": "TESTE", "$votanteId": "uid-a",
        }),
        # Bar sem adminEmail: "sem e-mail" não pode contar como igual a "sem admin".
        ("anonimo_NAO_vira_admin_de_bar_inexistente", "write_fila", False, {
            "auth": cliente_a, "root": {"bares": {}}, "$barId": "OUTRO", "now": AS_20H,
            "data": pedido_de_b, "newData": {**pedido_de_b, "timestampFila": 9999},
        }),
        ("nota_valida_dentro_do_intervalo_e_aceita", "validate_aval", True, {"newData": 3}),
        ("nota_acima_de_5_e_rejeitada", "validate_aval", False, {"newData": 6}),
        ("nota_zero_e_rejeitada", "validate_aval", False, {"newData": 0}),
        ("nota_como_string_e_rejeitada", "validate_aval", False, {"newData": "3"}),
    ]

    payload = {
        "regras": {
            "write_fila": regra_write_fila,
            "validate_ts": schema_fila["timestampFila"][".validate"],
            "validate_vezes": schema_fila["vezesCantadas"][".validate"],
            "write_aval": regra_write_avaliacoes,
            "validate_aval": regra_validate_avaliacoes,
        },
        "cenarios": [{"nome": nome, "regra": regra, "vars": vars_} for nome, regra, _esperado, vars_ in cenarios],
    }

    with tempfile.TemporaryDirectory() as tmp:
        script_path = Path(tmp) / "avaliador.js"
        entrada_path = Path(tmp) / "entrada.json"
        script_path.write_text(_JS_AVALIADOR_DE_REGRAS, encoding="utf-8")
        entrada_path.write_text(json.dumps(payload), encoding="utf-8")
        resultado = subprocess.run(
            ["node", str(script_path), str(entrada_path)],
            capture_output=True, text=True, timeout=30,
        )

    if resultado.returncode != 0:
        registrar("Regras de ownership (fila/$pedidoId e avaliacoes/$votanteId) rejeitam dono errado", False,
                   f"node falhou: {resultado.stderr.strip()}")
        return

    saida = {item["nome"]: item for item in json.loads(resultado.stdout)}
    falhas = []
    for nome, _regra, esperado, _vars in cenarios:
        item = saida.get(nome)
        if item is None:
            falhas.append(f"{nome}: sem resultado")
        elif item["erro"]:
            falhas.append(f"{nome}: erro ao avaliar ({item['erro']})")
        elif item["resultado"] != esperado:
            falhas.append(f"{nome}: esperado {esperado}, veio {item['resultado']}")

    registrar("Regras de ownership (fila/$pedidoId e avaliacoes/$votanteId) rejeitam dono errado", not falhas,
              "tudo certo" if not falhas else "; ".join(falhas))


# ---------------------------------------------------------------------------

def test_login_google_do_dj(browser, base_url):
    """Entrar com Google no modal do DJ: e-mail da lista abre o painel; e-mail
    fora da lista mostra aviso e volta para a sessão anônima de cliente."""
    context, page, erros = nova_pagina(browser, base_url, bar="citta")
    resultado = page.evaluate("""async () => {
        const chamadas = [];
        let emailDaVez = 'dono@gmail.com';
        const fakeAuth = {
            currentUser: null,
            signInWithPopup() {
                const user = { email: emailDaVez, emailVerified: true, isAnonymous: false, providerData: [{ providerId: 'google.com' }] };
                fakeAuth.currentUser = user;
                return Promise.resolve({ user });
            },
            signOut() { chamadas.push('signOut'); fakeAuth.currentUser = null; return Promise.resolve(); },
            signInAnonymously() { chamadas.push('anon'); return Promise.resolve(); },
        };
        const authFn = () => fakeAuth;
        authFn.GoogleAuthProvider = class { setCustomParameters() {} };
        window.firebase = { auth: authFn };
        ADMIN_EMAIL = 'dj@bar.com';
        useFirebase = true;
        const lidos = [];
        db = { ref(caminho) { lidos.push(caminho); return { once: () => Promise.resolve({ val: () => caminho === 'bares/citta/admins/dono@gmail,com' ? true : null }) }; } };
        const espera = () => new Promise(r => setTimeout(r, 150));

        showAdminModal();
        document.getElementById('admin-google-btn').click();
        await espera();
        const okAdmin = isAdminAuthenticated();
        const modalFechado = document.getElementById('admin-auth-modal').classList.contains('hidden');

        emailDaVez = 'outra@gmail.com';
        usuarioAtual = null; adminPorLista = false;
        showAdminModal();
        document.getElementById('admin-google-btn').click();
        await espera();
        const erro = document.getElementById('admin-google-error');
        return {
            okAdmin, modalFechado, lidos,
            foraDaListaNaoAdmin: !adminPorLista,
            erroVisivel: !erro.classList.contains('hidden'),
            erroTexto: erro.innerText,
            voltouAnonimo: chamadas.join(',') === 'signOut,anon',
        };
    }""")
    ok = (resultado["okAdmin"] and resultado["modalFechado"]
          and "bares/citta/admins/dono@gmail,com" in resultado["lidos"]
          and resultado["foraDaListaNaoAdmin"] and resultado["erroVisivel"]
          and "outra@gmail.com" in resultado["erroTexto"] and resultado["voltouAnonimo"]
          and not erros)
    registrar("Login Google do DJ: lista libera, fora da lista volta a cliente", ok,
              "tudo certo" if ok else f"{resultado} erros={erros}")
    context.close()


def test_exportar_relatorio_csv_e_impressao(browser, base_url):
    """Exportação do Relatório da Noite: CSV em ordem cronológica, com BOM,
    separador por idioma, células de fórmula neutralizadas, e versão de
    impressão com texto dos clientes escapado."""
    context, page, erros = nova_pagina(browser, base_url, bar="teste2")
    resultado = page.evaluate("""() => {
        historico = [
            {id: 2, deviceId: 'd2', nome: '=HYPERLINK("x")', mesa: '5', musica: 'Evidências; "ao vivo"', timestamp: new Date(2026, 0, 1, 22, 10).getTime(), horario: '22:30', mediaAvaliacao: 4.5, totalVotos: 2},
            {id: 1, deviceId: 'd1', nome: '<img src=x onerror=alert(1)>', mesa: '3', musica: 'Trem-Bala', timestamp: new Date(2026, 0, 1, 21, 5).getTime(), horario: '21:20', mediaAvaliacao: null, totalVotos: 0}
        ];
        contagemCantores = {};
        IDIOMA_ATUAL = 'pt';
        const dados = montarDadosRelatorio();
        const csvPt = gerarCSVRelatorio(dados);
        IDIOMA_ATUAL = 'en';
        const csvEn = gerarCSVRelatorio(dados);
        const html = gerarHtmlImpressaoRelatorio(dados);
        IDIOMA_ATUAL = 'pt';
        const div = document.createElement('div');
        div.innerHTML = html;
        return {
            csvPt, csvEn,
            temImg: !!div.querySelector('img'),
            temPico: html.includes('22h–23h') || html.includes('21h–22h'),
            linhasTabela: div.querySelectorAll('table:last-of-type tbody tr').length,
            nome: nomeArquivoRelatorio('csv')
        };
    }""")
    csv_pt = resultado["csvPt"]
    linhas = csv_pt.lstrip("﻿").strip().split("\r\n")
    ok = (
        csv_pt.startswith("﻿")
        and len(linhas) == 3
        and linhas[0].startswith("Ordem;")
        and "Trem-Bala" in linhas[1]                       # mais antiga primeiro
        and ';"\'=hyperlink(""x"")";' in linhas[2]          # fórmula neutralizada e aspas escapadas
        and '"Evidências; ""ao vivo"""' in linhas[2]          # separador dentro da célula vai entre aspas
        and "4,5" in linhas[2]
        and resultado["csvEn"].lstrip("﻿").startswith("Order,")
        and "4.5" in resultado["csvEn"]
        and not resultado["temImg"]
        and resultado["temPico"]
        and resultado["linhasTabela"] == 2
        and re.match(r"^relatorio-teste2-\d{4}-\d{2}-\d{2}\.csv$", resultado["nome"])
        and not erros
    )
    registrar("Exportar relatório: CSV seguro e versão de impressão escapada", ok, f"linhas={linhas}, extra={ {k: v for k, v in resultado.items() if k not in ('csvPt', 'csvEn')} }, erros={erros}")
    context.close()


def test_telao_nao_mostra_senha_do_wifi(browser, base_url):
    """O repositório é público: a senha do Wi-Fi não pode ficar escrita no
    display.html. O telão só orienta a pedir no balcão."""
    conteudo = (CAMINHO_INDEX.parent / "display.html").read_text(encoding="utf-8")
    m = re.search(r'class="wifi-password">([^<]*)<', conteudo)
    texto = m.group(1).strip() if m else ""
    ok = texto == "Senha: peça no balcão"
    registrar("Telão não mostra a senha do Wi-Fi", ok, "" if ok else f"texto atual: {texto!r}")


def main():
    global ARQUIVO_INDEX, CAMINHO_INDEX, CAMINHO_REGRAS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arquivo", default=None,
                         help="Caminho pro index.html a testar (padrão: o que está na mesma pasta que este script)")
    args = parser.parse_args()

    caminho_index = Path(args.arquivo) if args.arquivo else (Path(__file__).parent.parent / "index.html")
    if not caminho_index.exists():
        print(f"❌ Não encontrei o arquivo: {caminho_index}")
        sys.exit(2)

    pasta = caminho_index.parent.resolve()
    ARQUIVO_INDEX = caminho_index.name
    CAMINHO_INDEX = caminho_index.resolve()
    CAMINHO_REGRAS = Path(__file__).parent.parent / "database.rules.json"

    print(f"Testando: {caminho_index}")
    print(f"Servindo {pasta} por HTTP local (não mais file://, pra ficar mais fiel à produção)\n")

    with servidor_http(pasta) as base_url:
        with sync_playwright() as p:
            # Mapeia o domínio do Città (e um domínio qualquer) pro servidor local,
            # pra testar o "bar padrão por domínio" sem depender da internet.
            browser = p.chromium.launch(args=[
                f"--host-resolver-rules=MAP {DOMINIO_CITTA} 127.0.0.1, MAP {DOMINIO_OUTRO} 127.0.0.1",
                f"--proxy-bypass-list={DOMINIO_CITTA};{DOMINIO_OUTRO}",
            ])

            # Descobre automaticamente todas as funções test_* definidas acima.
            # Isso evita a lista manual ficar dessincronizada (havia 2 testes omitidos
            # e 1 chamada para função que já não existia na versão auditada).
            testes = [
                (nome, func) for nome, func in globals().items()
                if nome.startswith("test_") and callable(func)
            ]
            print(f"[DIAG] testes registrados: {len(testes)}")
            for nome, func in testes:
                try:
                    func(browser, base_url)
                except Exception:
                    registrar(
                        f"{nome} (exceção não tratada)",
                        False,
                        traceback.format_exc(),
                    )

            browser.close()

    total = len(RESULTADOS)
    falhas = [r for r in RESULTADOS if not r[1]]
    print(f"\n{'='*60}")
    print(f"{total - len(falhas)}/{total} testes passaram")
    if falhas:
        print("\nFALHARAM:")
        for nome, _, detalhe in falhas:
            print(f"  - {nome}  ({detalhe})")
        sys.exit(1)
    else:
        print("Tudo certo! ✅")
        sys.exit(0)


if __name__ == "__main__":
    main()
