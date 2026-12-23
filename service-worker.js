// Service Worker do Cantokê — cacheia só a "casca" estática do app.
//
// Regra de ouro: NUNCA cachear nada relacionado a Firebase Realtime Database,
// Firebase Auth ou YouTube Data API. Isso é dado ao vivo (fila, apresentação
// atual, login) — cachear por engano cria "fila fantasma" pro usuário.
//
// Versionamento: mude SW_VERSION a cada deploy que altere HTML/CSS/JS do
// shell. Isso troca o nome do cache, então o cache antigo fica órfão e é
// apagado no `activate` — nenhuma página fica presa numa versão velha.
const SW_VERSION = 'v5';
const CACHE_NAME = `cantoke-shell-${SW_VERSION}`;

// HTML "casca" do app — cacheados com estratégia network-first (ver fetch).
const SHELL_URLS = [
    './index.html',
    './display.html',
    './catalogo.html',
    './manifest.json',
    './pwa.js',
    './favicon.ico',
    './fontes/shrikhand-latin.woff2',
    './icons/icon-192.png',
    './icons/icon-512.png',
    './icons/icon-192-maskable.png',
    './icons/icon-512-maskable.png',
];

// Hosts de dado ao vivo — o Service Worker nunca intercepta essas requisições
// (nem cache-first, nem network-first: passam direto, como se o SW não existisse).
const NUNCA_CACHEAR_HOSTS = [
    'firebaseio.com',           // Realtime Database (fallback REST/long-polling)
    'firebasedatabase.app',     // Realtime Database (domínio novo)
    'identitytoolkit.googleapis.com', // Firebase Auth
    'securetoken.googleapis.com',     // Firebase Auth (refresh de token)
    'www.googleapis.com',       // YouTube Data API (busca de karaokê)
];

function ehDadoAoVivo(url) {
    return NUNCA_CACHEAR_HOSTS.some((host) => url.hostname === host || url.hostname.endsWith('.' + host));
}

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then((cache) => cache.addAll(SHELL_URLS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys()
            .then((nomes) => Promise.all(
                nomes
                    .filter((nome) => nome.startsWith('cantoke-shell-') && nome !== CACHE_NAME)
                    .map((nome) => caches.delete(nome))
            ))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const { request } = event;
    const url = new URL(request.url);

    // Só GET é cacheável; POST/PUT/etc (ex: gravações no Firebase) passam direto.
    if (request.method !== 'GET') return;

    // Dado ao vivo: nunca intercepta. Deixa o navegador/SDK cuidar da requisição.
    if (ehDadoAoVivo(url)) return;

    const ehNavegacaoHTML = request.mode === 'navigate' || request.destination === 'document';

    if (ehNavegacaoHTML) {
        event.respondWith(networkFirst(request));
    } else if (url.origin === self.location.origin) {
        // Arquivos do próprio site (pwa.js, manifest, ícones): antes eram
        // cache-first, o que deixava uma versão velha do pwa.js presa no tablet
        // até alguém lembrar de trocar o SW_VERSION. Agora serve do cache (rápido,
        // funciona offline) e atualiza em segundo plano pra próxima vez.
        event.respondWith(staleWhileRevalidate(event, request));
    } else {
        event.respondWith(cacheFirst(request));
    }
});

// Quanto tempo esperar a rede antes de cair pro cache numa navegação. O wifi do
// bar às vezes não "cai" de vez: fica pendurado, e o fetch demora dezenas de
// segundos pra falhar — o tablet do DJ ficaria em tela branca nesse meio-tempo
// (ex: no reload ao voltar de segundo plano). Só usa o atalho se houver versão
// salva; sem cache, espera a rede normalmente.
const TIMEOUT_NAVEGACAO_MS = 5000;

// Busca a página no cache. Primeiro a URL exata (com ?bar=...); se não tiver,
// a mesma página sem a query — o install só salva "./index.html" puro, e o
// BAR_ID é lido da URL no navegador, então o HTML serve pra qualquer bar.
async function buscarPaginaNoCache(request) {
    const cache = await caches.open(CACHE_NAME);
    return (await cache.match(request)) || (await cache.match(request, { ignoreSearch: true }));
}

// network-first: tenta buscar a versão mais nova da página; usa o cache se a
// rede falhar OU demorar demais (ex: wifi caiu/travou no meio da sessão ao vivo).
async function networkFirst(request) {
    const buscaNaRede = fetch(request).then(async (resposta) => {
        // Só salva resposta boa — um 404/500 momentâneo do GitHub Pages não pode
        // substituir a última versão boa que estava no cache.
        if (resposta.ok) {
            const cache = await caches.open(CACHE_NAME);
            await cache.put(request, resposta.clone());
        }
        return resposta;
    });

    try {
        const cacheado = await buscarPaginaNoCache(request);
        if (!cacheado) return await buscaNaRede;

        let timer;
        const timeout = new Promise((resolve) => {
            timer = setTimeout(() => resolve(cacheado), TIMEOUT_NAVEGACAO_MS);
        });
        const resposta = await Promise.race([
            buscaNaRede.catch(() => cacheado),
            timeout,
        ]);
        clearTimeout(timer);
        // Rede respondeu com erro (ex: 503) mas temos versão boa salva: usa ela.
        if (!resposta.ok && resposta !== cacheado) return cacheado;
        return resposta;
    } catch (erro) {
        const cacheado = await buscarPaginaNoCache(request);
        if (cacheado) return cacheado;
        return new Response(
            '<!DOCTYPE html><html lang="pt-br"><head><meta charset="UTF-8">' +
            '<title>Sem conexão — Cantokê</title></head>' +
            '<body style="font-family:sans-serif;background:#150a0f;color:#f7ecd9;' +
            'display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center;padding:24px;">' +
            '<div><h1>Sem conexão</h1><p>Não foi possível carregar esta página e não há uma versão salva no celular.<br>' +
            'Verifique o wifi/dados — a página recarrega sozinha quando a internet voltar.</p>' +
            '<button onclick="location.reload()" style="margin-top:16px;padding:12px 24px;font-size:16px;' +
            'border:0;border-radius:8px;background:#f7ecd9;color:#150a0f;cursor:pointer;">Tentar de novo</button></div>' +
            '<script>window.addEventListener("online",function(){setTimeout(function(){location.reload();},1000);});' +
            'setInterval(function(){if(navigator.onLine)location.reload();},30000);</script></body></html>',
            { status: 200, headers: { 'Content-Type': 'text/html; charset=UTF-8' } }
        );
    }
}

// stale-while-revalidate: responde na hora com o que tem no cache e, em paralelo,
// busca a versão nova pra atualizar o cache (event.waitUntil mantém o SW vivo
// até terminar). Sem cache ainda, espera a rede.
async function staleWhileRevalidate(event, request) {
    const cache = await caches.open(CACHE_NAME);
    const cacheado = await cache.match(request);
    const atualizacao = fetch(request)
        .then((resposta) => {
            if (resposta.ok) return cache.put(request, resposta.clone()).then(() => resposta);
            return resposta;
        });
    if (cacheado) {
        event.waitUntil(atualizacao.catch(() => {}));
        return cacheado;
    }
    try {
        return await atualizacao;
    } catch (erro) {
        return Response.error();
    }
}

// cache-first: assets estáticos versionados (CDN do Tailwind, Font Awesome,
// Google Fonts, SDK do Firebase, ícones) — raramente mudam, então serve do
// cache direto e só busca na rede se ainda não tiver.
async function cacheFirst(request) {
    const cache = await caches.open(CACHE_NAME);
    const cacheado = await cache.match(request);
    if (cacheado) return cacheado;

    try {
        const resposta = await fetch(request);
        if (resposta.ok || resposta.type === 'opaque') {
            cache.put(request, resposta.clone());
        }
        return resposta;
    } catch (erro) {
        return Response.error();
    }
}

// Toque na notificação "sua vez está chegando": volta pra aba do Cantokê que
// já estava aberta (ou abre uma nova no endereço do bar, se ela foi fechada).
self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    const destino = (event.notification.data && event.notification.data.url) || './index.html';
    event.waitUntil(
        self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((abas) => {
            const aba = abas.find((c) => c.url.split('#')[0] === destino.split('#')[0]) || abas[0];
            if (aba && 'focus' in aba) return aba.focus();
            if (self.clients.openWindow) return self.clients.openWindow(destino);
            return undefined;
        })
    );
});
