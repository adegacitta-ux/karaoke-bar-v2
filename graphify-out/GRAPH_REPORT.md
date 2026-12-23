# Graph Report - karaoke-bar-v2  (2026-12-23)

## Corpus Check
- 29 files · ~95,808 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 365 nodes · 595 edges · 49 communities (20 shown, 29 thin omitted)
- Extraction: 99% EXTRACTED · 1% INFERRED · 0% AMBIGUOUS · INFERRED: 5 edges (avg confidence: 0.77)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `418a61a7`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Karaoke Manager App (index.html)
- Graphify Skill (/graphify)
- registrar
- _montar_fila
- admins-google.test.mjs
- preencher_pedido
- novo_contexto_sem_firebase
- nova_pagina
- fluxo-firebase.test.mjs
- devDependencies
- bares/$barId multi-tenant structure
- test_contraste_de_cores_no_modo_escuro
- Migração de segurança — fila por array → mapa por pedido
- test_karaoke.py
- manifest.json
- Checklist manual de teste do PWA — Cantokê
- Mapa das regras de ordenação da fila — Cantokê
- service-worker.js
- Frontend Design
- README.md
- LEIA.md
- test_suspeita_nao_apareceu_duas_vezes_seguidas_mantem_contagem_consistente
- test_contagem_dupla_nao_vira_pessoa_nova
- test_chamar_dupla_atualiza_pedidos_dos_integrantes
- alternarModoEscuro() / modo escuro (dark mode)
- verificarMinhaVez() / 'sua vez' notification system
- test_modo_semi_automatico_chama_proximo_sozinho
- test_modo_semi_automatico_desligado_nao_chama_sozinho
- test_chamada_automatica_usa_topo_atual_da_fila_no_disparo
- test_dois_pedidos_simultaneos_nao_se_perdem
- test_retentativa_automatica_apos_permission_denied_no_pedido
- test_limite_de_creditos_libera_com_fila_curta
- test_indicador_creditos_aparece_no_limiar
- test_indicador_creditos_minutos_ate_liberar
- test_fila_continua_fechada_depois_da_meia_noite
- test_historico_paginado_no_cliente
- test_aviso_previo_quando_a_vez_esta_chegando
- test_reload_do_dj_fica_adiado_sem_internet
- test_ranking_cantores_mostra_nome_de_apresentacao_nao_finalizada
- test_horario_de_pico
- test_voto_que_falha_avisa_a_pessoa
- test_voto_nao_reconstroi_a_tela
- test_historico_permanente_limita_a_90_dias
- test_login_google_do_dj
- test_fila_mantem_sequencia_quando_so_sobra_a_mesma_pessoa
- test_fila_separa_mesma_pessoa_mesmo_com_prioridade_muito_diferente
- test_finalizar_apresentacao_nao_deixa_mesma_pessoa_como_proxima
- test_suspeita_fila_curta_conta_ausentes_como_gente_esperando

## God Nodes (most connected - your core abstractions)
1. `registrar()` - 93 edges
2. `nova_pagina()` - 84 edges
3. `preencher_pedido()` - 24 edges
4. `Graphify Skill (/graphify)` - 13 edges
5. `novo_contexto_sem_firebase()` - 12 edges
6. `Karaoke Manager App (index.html)` - 11 edges
7. `Refactoring Plan Overview` - 10 edges
8. `_pedido_js()` - 9 edges
9. `_montar_fila()` - 9 edges
10. `aguardar_tailwind()` - 7 edges

## Surprising Connections (you probably didn't know these)
- `Work Memory Self-Improving Reflect Loop` --semantically_similar_to--> `historicoPermanente (Firebase RTDB path)`  [INFERRED] [semantically similar]
  .claude/skills/graphify/references/query.md → index.html
- `Karaoke Bar v2 README` --conceptually_related_to--> `Karaoke Manager App (index.html)`  [INFERRED]
  README.md → index.html
- `escolherMusica()` --references--> `Karaoke Manager App (index.html)`  [EXTRACTED]
  catalogo.html → index.html
- `QR Code linking to index.html` --references--> `Karaoke Manager App (index.html)`  [EXTRACTED]
  display.html → index.html
- `Song Catalog Page (catalogo.html)` --references--> `Karaoke Manager App (index.html)`  [EXTRACTED]
  catalogo.html → index.html

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Graphify Build to Update to Query Pipeline** — _claude_skills_graphify_skill_graphify, _claude_skills_graphify_references_extraction_spec_extraction_subagent_prompt, _claude_skills_graphify_references_update_incremental_update, _claude_skills_graphify_references_query_query_path_explain [EXTRACTED 1.00]
- **Multi-Tenant Bar Coordination via Firebase RTDB** — index_html_karaoke_manager_page, catalogo_html_catalog_page, display_html_display_page, index_html_bares_barid_structure [EXTRACTED 1.00]
- **Karaoke Request-to-History Lifecycle** — index_html_adicionarpedido, index_html_atualizarfilaatomica, index_html_acaoproximo, index_html_acaofinalizarapresentacao, index_html_registrarnohistoricopermanente [INFERRED 0.85]

## Communities (49 total, 29 thin omitted)

### Community 0 - "Karaoke Manager App (index.html)"
Cohesion: 0.10
Nodes (22): Song Catalog Page (catalogo.html), CATALOGO_MUSICAS fixed song list, escolherMusica(), Big-Screen Display (display.html), QR Code linking to index.html, Hardcoded firebaseConfig, Karaoke Manager App (index.html), switchTab() (+14 more)

### Community 1 - "Graphify Skill (/graphify)"
Cohesion: 0.07
Nodes (24): Graphify Skill Pointer (.claude/CLAUDE.md), /graphify add <url>, --watch (auto-rebuild watcher), Export flags (wiki/neo4j/falkordb/svg/graphml/mcp/benchmark), Extraction Subagent Prompt Spec, GitHub Clone & Cross-Repo Merge, Native CLAUDE.md Integration, Post-Commit Auto-Rebuild Hook (+16 more)

### Community 2 - "registrar"
Cohesion: 0.09
Nodes (23): Nome completo sem acento/caixa/espaço extra e mesa sem zero à esquerda ("Mesa…, Mesmo aparelho: trocar de mesa (com qualquer nome) ou acrescentar sobrenome…, resetarNoite() não usa mais o confirm() nativo do navegador (fácil de clicar…, O banner de 'sem conexão' existe, começa escondido, e pode ser mostrado (a…, O banner vermelho só aparece depois de alguns segundos sem conexão (o…, Nome, música e mesa digitados pelo cliente entram em vários lugares via…, O painel 'Relatórios da Noite' calcula total de músicas, pessoas diferentes,…, No modo escuro, conquistas e subtítulos dos destaques não podem ficar com texto… (+15 more)

### Community 3 - "_montar_fila"
Cohesion: 0.16
Nodes (18): _montar_fila(), _pedido_js(), (a) 3 pessoas novas (0 cantadas, < 75 min) + 1 pessoa com 2 cantadas esperando…, (b) 2 atrasados + 2 novos -> atrasado, novo, atrasado, novo., (c) Sem nenhum atrasado, a ordem é a de sempre: vezesCantadas e chegada. Quando…, (d) Mesma pessoa com um pedido atrasado e um normal: os dois não aparecem…, (e) Último cantor no topo é trocado por alguém do MESMO grupo; se não houver…, O telão (display.html) tem a própria cópia da ordenação; ela precisa produzir a… (+10 more)

### Community 4 - "admins-google.test.mjs"
Cohesion: 0.14
Nodes (13): a2, anon, criar(), dj, dj2, google, googleMaiusc, googleNaoVerif (+5 more)

### Community 5 - "preencher_pedido"
Cohesion: 0.07
Nodes (28): preencher_pedido(), Marcar Ausente" (quando o DJ chama e a pessoa não aparece) precisa sumir da…, Voltou" precisa somar o tempo que a pessoa ficou ausente ao timestampFila (como…, No modo local, um pedido ausente há mais de MINUTOS_MAX_AUSENTE é removido sem…, No Firebase, pedidos expirados só são removidos após autenticação do DJ; sem…, Não Apareceu" (no card "Cantando Agora") precisa cobrir o caso em que o DJ já…, A chave de contagem é por nome completo + mesa; a anti-sequência segue pela…, Teto de créditos por dispositivo: depois de LIMITE_PEDIDOS_ATIVOS_POR_DEVICE… (+20 more)

### Community 6 - "novo_contexto_sem_firebase"
Cohesion: 0.12
Nodes (19): aguardar_tailwind(), novo_contexto_sem_firebase(), Cria contexto Playwright que nunca carrega o SDK nem acessa endpoints Firebase…, O aviso sobre a limitação de notificação no iPhone só aparece pra quem está…, Com o service worker ativo, recarregar a página sem internet ainda abre o app…, O catálogo agora é uma página separada (catalogo.html), em formato de lista…, Clicar numa música no catálogo leva de volta pra tela de pedidos já com o…, O status do telão usa #connection-status/#connection-label e deve refletir a… (+11 more)

### Community 7 - "nova_pagina"
Cohesion: 0.08
Nodes (24): nova_pagina(), PR B: se a fila ficar vazia durante a contagem (ex: a própria pessoa cancela o…, Painel do DJ: ao clicar em "Finalizar Apresentação", toca aplausos só se a…, Em vez de um listener só no nó inteiro do bar (que reenviava fila + histórico +…, O histórico completo só é baixado quando alguém realmente pede pra ver tudo…, Labels associados aos campos (via for/id), ícones decorativos marcados como…, Exportação do Relatório da Noite: CSV em ordem cronológica, com BOM, separador…, A fila prioriza quem cantou menos; em empate, respeita a chegada, inclusive o… (+16 more)

### Community 8 - "fluxo-firebase.test.mjs"
Cohesion: 0.15
Nodes (10): abrir(), abrirDJ(), AQUI, banco(), historicoNoBanco(), RAIZ, regras, semear() (+2 more)

### Community 9 - "devDependencies"
Cohesion: 0.13
Nodes (14): firebase, @firebase/rules-unit-testing, firebase-tools, playwright, devDependencies, firebase, @firebase/rules-unit-testing, firebase-tools (+6 more)

### Community 10 - "bares/$barId multi-tenant structure"
Cohesion: 0.50
Nodes (5): BAR_ID (catalogo.html), BAR_ID (display.html), bares/$barId multi-tenant structure, BAR_ID / obterBarId(), caminhoBar() Firebase path builder

### Community 11 - "test_contraste_de_cores_no_modo_escuro"
Cohesion: 0.33
Nodes (6): _contraste(), Calcula a taxa de contraste entre duas cores hex, seguindo a fórmula do WCAG.…, Converte 'rgb(134, 239, 172)' pra '#86efac'., Vários textos coloridos (verde, amarelo, laranja, vermelho, azul) tinham o…, _rgb_para_hex(), test_contraste_de_cores_no_modo_escuro()

### Community 12 - "Migração de segurança — fila por array → mapa por pedido"
Cohesion: 0.14
Nodes (13): 1. Fila: array → mapa por pedido, 2. Avaliações: votanteId de localStorage → uid de auth, `adicionarPedido()`, Antes, Antes, `cancelarMeuPedido(id)`, Depois, Depois (+5 more)

### Community 13 - "test_karaoke.py"
Cohesion: 0.09
Nodes (22): main(), _porta_livre(), O botão de modo escuro alterna a classe no <body>, muda o ícone (lua/sol), e a…, O toggle "Anunciar por voz" do painel do DJ é uma preferência só desse…, Painel do DJ: quando a fila ativa estava vazia e chega um pedido novo pelo…, Nome vazio, música vazia e mesa em formato inválido devem ser bloqueados no…, Gente às vezes cola o link do YouTube direto no campo "Nome da Música" em vez…, Destaques da noite: pódio por contagem (nome+mesa), mais aplaudida com mínimo… (+14 more)

### Community 14 - "manifest.json"
Cohesion: 0.15
Nodes (12): background_color, description, display, icons, id, lang, name, orientation (+4 more)

### Community 15 - "Checklist manual de teste do PWA — Cantokê"
Cohesion: 0.20
Nodes (9): 1. Prompt de instalação aparece, 2. App abre em modo standalone, 3. Fila em tempo real continua funcionando normalmente após instalado, 4. Comportamento quando o wifi cai no meio de uma sessão ao vivo, Android Chrome, Checklist manual de teste do PWA — Cantokê, iOS Safari, Limitações conhecidas (não são bugs, são o esperado) (+1 more)

### Community 16 - "Mapa das regras de ordenação da fila — Cantokê"
Cohesion: 0.25
Nodes (7): As 7 regras que mexem na fila hoje, Combinações de risco — ainda sem teste de interação, Identidade usada na contagem e na anti-sequência, Mapa das regras de ordenação da fila — Cantokê, Ordem de aplicação (precedência), Próximo passo sugerido, ✅ RESOLVIDO — ausentes não contam para o bypass de fila curta

### Community 17 - "service-worker.js"
Cohesion: 0.29
Nodes (4): buscarPaginaNoCache(), networkFirst(), NUNCA_CACHEAR_HOSTS, SHELL_URLS

### Community 18 - "Frontend Design"
Cohesion: 0.29
Nodes (6): Design principles, Frontend Design, Ground it in the subject, More on writing in design, Process: brainstorm, explore, plan, critique, build, critique again, Restraint and self-critique

## Knowledge Gaps
- **85 isolated node(s):** `name`, `short_name`, `description`, `id`, `start_url` (+80 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **29 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `registrar()` connect `registrar` to `_montar_fila`, `preencher_pedido`, `novo_contexto_sem_firebase`, `nova_pagina`, `test_contraste_de_cores_no_modo_escuro`, `test_karaoke.py`, `test_suspeita_nao_apareceu_duas_vezes_seguidas_mantem_contagem_consistente`, `test_contagem_dupla_nao_vira_pessoa_nova`, `test_chamar_dupla_atualiza_pedidos_dos_integrantes`, `test_modo_semi_automatico_chama_proximo_sozinho`, `test_modo_semi_automatico_desligado_nao_chama_sozinho`, `test_chamada_automatica_usa_topo_atual_da_fila_no_disparo`, `test_dois_pedidos_simultaneos_nao_se_perdem`, `test_retentativa_automatica_apos_permission_denied_no_pedido`, `test_limite_de_creditos_libera_com_fila_curta`, `test_indicador_creditos_aparece_no_limiar`, `test_indicador_creditos_minutos_ate_liberar`, `test_fila_continua_fechada_depois_da_meia_noite`, `test_historico_paginado_no_cliente`, `test_aviso_previo_quando_a_vez_esta_chegando`, `test_reload_do_dj_fica_adiado_sem_internet`, `test_ranking_cantores_mostra_nome_de_apresentacao_nao_finalizada`, `test_horario_de_pico`, `test_voto_que_falha_avisa_a_pessoa`, `test_voto_nao_reconstroi_a_tela`, `test_historico_permanente_limita_a_90_dias`, `test_login_google_do_dj`, `test_fila_mantem_sequencia_quando_so_sobra_a_mesma_pessoa`, `test_fila_separa_mesma_pessoa_mesmo_com_prioridade_muito_diferente`, `test_finalizar_apresentacao_nao_deixa_mesma_pessoa_como_proxima`, `test_suspeita_fila_curta_conta_ausentes_como_gente_esperando`?**
  _High betweenness centrality (0.082) - this node is a cross-community bridge._
- **Why does `nova_pagina()` connect `nova_pagina` to `registrar`, `_montar_fila`, `preencher_pedido`, `novo_contexto_sem_firebase`, `test_contraste_de_cores_no_modo_escuro`, `test_karaoke.py`, `test_suspeita_nao_apareceu_duas_vezes_seguidas_mantem_contagem_consistente`, `test_contagem_dupla_nao_vira_pessoa_nova`, `test_chamar_dupla_atualiza_pedidos_dos_integrantes`, `test_modo_semi_automatico_chama_proximo_sozinho`, `test_modo_semi_automatico_desligado_nao_chama_sozinho`, `test_chamada_automatica_usa_topo_atual_da_fila_no_disparo`, `test_dois_pedidos_simultaneos_nao_se_perdem`, `test_retentativa_automatica_apos_permission_denied_no_pedido`, `test_limite_de_creditos_libera_com_fila_curta`, `test_indicador_creditos_aparece_no_limiar`, `test_indicador_creditos_minutos_ate_liberar`, `test_fila_continua_fechada_depois_da_meia_noite`, `test_historico_paginado_no_cliente`, `test_aviso_previo_quando_a_vez_esta_chegando`, `test_reload_do_dj_fica_adiado_sem_internet`, `test_ranking_cantores_mostra_nome_de_apresentacao_nao_finalizada`, `test_horario_de_pico`, `test_voto_que_falha_avisa_a_pessoa`, `test_voto_nao_reconstroi_a_tela`, `test_historico_permanente_limita_a_90_dias`, `test_login_google_do_dj`, `test_fila_mantem_sequencia_quando_so_sobra_a_mesma_pessoa`, `test_fila_separa_mesma_pessoa_mesmo_com_prioridade_muito_diferente`, `test_finalizar_apresentacao_nao_deixa_mesma_pessoa_como_proxima`, `test_suspeita_fila_curta_conta_ausentes_como_gente_esperando`?**
  _High betweenness centrality (0.062) - this node is a cross-community bridge._
- **What connects `name`, `short_name`, `description` to the rest of the system?**
  _85 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Karaoke Manager App (index.html)` be split into smaller, more focused modules?**
  _Cohesion score 0.10144927536231885 - nodes in this community are weakly interconnected._
- **Should `Graphify Skill (/graphify)` be split into smaller, more focused modules?**
  _Cohesion score 0.07311827956989247 - nodes in this community are weakly interconnected._
- **Should `registrar` be split into smaller, more focused modules?**
  _Cohesion score 0.08695652173913043 - nodes in this community are weakly interconnected._
- **Should `admins-google.test.mjs` be split into smaller, more focused modules?**
  _Cohesion score 0.14166666666666666 - nodes in this community are weakly interconnected._