// Fluxos que só existem com o Firebase de verdade (a suíte Python roda em modo
// local): abre as páginas num navegador ligado aos emuladores de Auth e banco.
import { chromium } from "playwright";
import { readFileSync, readFile } from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
const AQUI = path.dirname(fileURLToPath(import.meta.url)), RAIZ = path.join(AQUI, "../..");
const DB = "http://127.0.0.1:9000/", NS = "?ns=demo-karaoke-default-rtdb", K = "bares/citta/karaoke";
const banco = async (metodo, caminho, corpo) => {
  const r = await fetch(DB + caminho + ".json" + NS, { method: metodo, headers: { Authorization: "Bearer owner" }, body: corpo === undefined ? undefined : typeof corpo === "string" ? corpo : JSON.stringify(corpo) });
  if (!r.ok) throw new Error(`${metodo} ${caminho}: ${r.status} ${await r.text()}`);
  return r.json();
};
// Regras reais, só sem a janela 12h–23h (senão o resultado dependeria da hora).
const JANELA = " && (now - 10800000) % 86400000 >= 43200000 && (now - 10800000) % 86400000 < 82800000";
const regras = readFileSync(path.join(RAIZ, "database.rules.json"), "utf8");
if (!regras.includes(JANELA)) throw new Error("A janela de horário mudou em database.rules.json; atualize este teste.");
await banco("PUT", ".settings/rules", regras.replace(JANELA, ""));
await fetch("http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/accounts:signUp?key=x", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email: "dj@x.com", password: "senha123", returnSecureToken: true }) });

const TIPOS = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".png": "image/png" };
const servidor = http.createServer((q, s) => {
  const f = path.join(RAIZ, decodeURIComponent(q.url.split("?")[0]));
  readFile(f, (e, d) => { s.writeHead(e ? 404 : 200, { "content-type": TIPOS[path.extname(f)] || "text/plain" }); s.end(d); });
});
await new Promise(r => servidor.listen(0, "127.0.0.1", r));
const URL_BASE = `http://127.0.0.1:${servidor.address().port}/`;
const navegador = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});

async function abrir(url = "index.html?bar=citta", serviceWorkers = "block") {
  const ctx = await navegador.newContext({ serviceWorkers });
  await ctx.route(u => !u.href.startsWith("http://127.0.0.1"), rota => {
    const u = rota.request().url(), m = u.match(/firebase-(app|database|auth)-compat\.js/);
    if (u.includes("youtube/v3")) return rota.fulfill({ json: { items: [{ id: { videoId: "abc" }, snippet: { title: "Guns N&#39; Roses &amp; Cia", channelTitle: "c" } }] } });
    if (!m) return rota.abort();
    // SDK do npm, com initializeApp apontado pros emuladores.
    let js = readFileSync(path.join(AQUI, `node_modules/firebase/firebase-${m[1]}-compat.js`), "utf8");
    if (m[1] !== "app") js += `\n;if(!window.__emu){window.__emu=1;const i=firebase.initializeApp;firebase.initializeApp=c=>{const a=i.call(firebase,{...c,projectId:"demo-karaoke",databaseURL:"${DB}${NS}"});if(firebase.auth)firebase.auth().useEmulator("http://127.0.0.1:9099",{disableWarnings:true});return a}}`;
    return rota.fulfill({ contentType: "text/javascript", body: js });
  });
  const p = await ctx.newPage();
  p.avisos = [];
  p.on("dialog", d => { p.avisos.push(d.message()); d.accept(); });
  p.on("pageerror", e => p.avisos.push("ERRO " + e.message));
  await p.goto(URL_BASE + url);
  if (url.startsWith("index")) await p.waitForFunction(() => filaCarregada && apresentacaoCarregada && currentUid());
  else await p.waitForFunction(() => connectionConfirmed);
  return p;
}
async function abrirDJ() {
  const p = await abrir();
  await p.evaluate(() => firebase.auth().signInWithEmailAndPassword(ADMIN_EMAIL, "senha123").then(() => switchTab("admin")));
  await p.waitForFunction(() => historicoCompletoCarregado);
  return p;
}
const ID = n => 1797998000000 + n;
const pedido = (nome, extra = {}) => ({ nome, mesa: "5", musica: "M" + nome, artista: "x", deviceId: "dev-" + nome, timestamp: Date.now(), timestampFila: Date.now(), vezesCantadas: 0, criadoPor: "u-" + nome, ...extra });
const semear = karaoke => banco("PUT", "bares/citta", { config: { adminEmail: "dj@x.com", nome: "Città" }, karaoke });
const ate = async (f, ms = 6000) => { const fim = Date.now() + ms; for (;;) { const v = await f(); if (v || Date.now() > fim) return v; await new Promise(r => setTimeout(r, 100)); } };
const historicoNoBanco = async () => Object.values(await banco("GET", K + "/historico") || {}).map(h => h.nome).join();
const pedir = (p, artista) => p.evaluate(artista => {
  previsaoPassaDoHorarioLimite = () => false; atualizarUI();
  for (const [id, v] of Object.entries({ "input-nome": "Ana", "input-mesa": "5", "input-musica": "Evidências", "input-artista": artista })) document.getElementById(id).value = v;
  document.getElementById("form-pedido").requestSubmit();
}, artista);
let ok = 0, falhas = 0;
async function teste(nome, f) {
  try { const d = await f(); if (d !== true) throw new Error(JSON.stringify(d)); ok++; console.log("ok   ", nome); }
  catch (e) { falhas++; console.log("FALHA", nome, "—", e.message); }
  for (const c of navegador.contexts()) await c.close();
}

await teste("Recarregar a página mantém 'Seus Pedidos' e o botão de cancelar", async () => {
  await semear({ manualFechada: false });
  const p = await abrir(); await pedir(p, "CX");
  await p.waitForSelector("#lista-meus-pedidos li", { state: "attached" });
  await p.reload(); await p.waitForFunction(() => filaCarregada && apresentacaoCarregada);
  const visto = await p.evaluate(() => [fila.length, document.querySelectorAll("#lista-meus-pedidos li button").length]);
  return visto.join() === "1,1" || visto;
});
await teste("HTML em deviceId/YouTube já gravado não executa em nenhuma tela", async () => {
  const mau = '"><img src=x onerror=window.__xss=1>';
  const item = pedido("Eva", { deviceId: mau, youtubeUrl: 'https://youtube.com/' + mau });
  await semear({ fila: { [ID(1)]: item }, historico: [{ ...item, id: ID(0) }], dispositivosBloqueados: { '"><img src=x onerror=window\u2024__xss=1>': true } });
  const telas = [await abrir(), await abrirDJ()];
  await telas[0].waitForTimeout(500);
  const r = [];
  for (const p of telas) r.push(await p.evaluate(() => [!!window.__xss, document.querySelectorAll('img[src="x"]').length, document.querySelectorAll("#tabela-fila tr").length].join()));
  return r.every(x => x === "false,0,1") || r;
});
await teste("DJ sobe e desce pedidos, e o telão mostra a mesma ordem", async () => {
  await semear({ fila: { [ID(1)]: pedido("Ze"), [ID(2)]: pedido("Bia", { timestampFila: Date.now() + 1000 }) } });
  const d = await abrirDJ(), t = await abrir("display.html?bar=citta");
  const ordem = () => d.evaluate(() => fila.map(p => p.nome).join());
  await d.evaluate(id => acaoSubir(id), ID(2));
  if (!await ate(async () => await ordem() === "Bia,Ze")) return [await ordem(), d.avisos];
  if (!await ate(() => t.evaluate(() => document.getElementById("singer-name").textContent === "Bia"))) return "telão não acompanhou";
  await d.evaluate(id => acaoPular(id), ID(2));
  return await ate(async () => await ordem() === "Ze,Bia") || [await ordem(), d.avisos];
});
await teste("Quem voltou da ausência pode ser chamado", async () => {
  await semear({ fila: { [ID(1)]: pedido("Ze", { ausenteDesde: Date.now() - 60000 }) } });
  const d = await abrirDJ();
  await d.evaluate(id => acaoVoltouAusencia(id), ID(1));
  const botao = await ate(() => d.evaluate(() => (document.getElementById("tabela-fila").innerHTML.match(/acaoProximo\([^)]*\)/) || [])[0]));
  if (botao !== `acaoProximo(${ID(1)})`) return botao;
  await d.click('#tabela-fila button[title="Chamar Próximo"]', { force: true }).catch(() => d.evaluate(id => acaoProximo(id), ID(1)));
  return await ate(async () => (await banco("GET", K + "/apresentacaoAtual/nome")) === "Ze") || d.avisos;
});
await teste("Dois DJs: histórico completo, sem ressuscitar a noite anterior", async () => {
  await semear({ fila: { [ID(1)]: pedido("Ze"), [ID(2)]: pedido("Bia"), [ID(3)]: pedido("Caio") }, historico: [pedido("Antiga", { id: ID(0) })] });
  const a = await abrirDJ(), b = await abrirDJ();
  const canta = async (p, id, esperado) => {
    await p.waitForFunction(id => !apresentacaoAtual && fila.some(x => x.id === id), id);
    await p.evaluate(id => acaoProximo(id), id);
    await p.waitForFunction(id => apresentacaoAtual && apresentacaoAtual.id === id && !fila.some(x => x.id === id), id);
    await p.evaluate(() => acaoFinalizarApresentacao());
    if (!await ate(async () => await historicoNoBanco() === esperado)) throw new Error(`esperado ${esperado}, veio ${await historicoNoBanco()}`);
  };
  await canta(a, ID(1), "Ze,Antiga");
  await canta(b, ID(2), "Bia,Ze,Antiga");
  // As duas telas finalizam a MESMA apresentação: entra uma vez só.
  await a.waitForFunction(() => !apresentacaoAtual); await a.evaluate(id => acaoProximo(id), ID(3));
  for (const p of [a, b]) await p.waitForFunction(id => apresentacaoAtual && apresentacaoAtual.id === id, ID(3));
  await Promise.all([a, b].map(p => p.evaluate(() => acaoFinalizarApresentacao())));
  await a.waitForTimeout(800);
  if (await historicoNoBanco() !== "Caio,Bia,Ze,Antiga") return await historicoNoBanco();
  await a.evaluate(() => { resetarNoite(); document.getElementById("reset-noite-input").value = "APAGAR"; handleResetNoiteSubmit(new Event("submit")); });
  if (!await ate(async () => await historicoNoBanco() === "")) return "reset não limpou";
  await banco("PUT", `${K}/fila/${ID(4)}`, pedido("Nova"));
  await canta(b, ID(4), "Nova");
  return await ate(() => a.evaluate(() => historico.map(h => h.nome).join() === "Nova")) && !a.avisos.length && !b.avisos.length || [a.avisos, b.avisos];
});
await teste("Restos de voto sem cantor não travam o DJ nem o telão", async () => {
  await semear({ fila: { [ID(1)]: pedido("Ze") }, apresentacaoAtual: { avaliacoes: { u: 5 } } });
  const d = await abrirDJ(), t = await abrir("display.html?bar=citta");
  if (!await ate(() => t.evaluate(() => document.getElementById("singer-name").textContent === "Ze"))) return "telão mostrou fantasma";
  await d.evaluate(id => acaoProximo(id), ID(1));
  return await ate(async () => (await banco("GET", K + "/apresentacaoAtual/nome")) === "Ze") || d.avisos;
});
await teste("Telão mostra o pódio com a contagem nova, com acento", async () => {
  await semear({ fila: { [ID(1)]: pedido("José") } });
  const d = await abrirDJ(); await d.evaluate(id => acaoProximo(id), ID(1));
  const t = await abrir("display.html?bar=citta");
  const ler = () => t.evaluate(() => JSON.stringify(calcularDestaques(ultimoHistorico, ultimaContagem, ultimaApresentacao).podio));
  return await ate(async () => await ler() === '[{"nome":"José · Mesa 5","qtd":1}]') || ler();
});
await teste("Artista longo é avisado no formulário; erro no envio devolve o rótulo do botão", async () => {
  await semear({ manualFechada: false });
  const p = await abrir(); await pedir(p, "x".repeat(90));
  if (!await p.evaluate(() => !document.getElementById("erro-artista").classList.contains("hidden"))) return "sem aviso no artista";
  await p.evaluate(() => { DEVICE_ID = "id inválido"; }); // recusado pelas regras
  await pedir(p, "CX");
  await ate(() => p.avisos.length);
  const b = await p.evaluate(() => [document.getElementById("btn-enviar").textContent, document.getElementById("btn-enviar").disabled]);
  return p.avisos.length === 1 && b[0] === "ENVIAR PEDIDO" && !b[1] || [b, p.avisos];
});
await teste("Título do YouTube chega sem códigos HTML", async () => {
  const p = await abrir();
  await p.evaluate(() => { document.getElementById("youtube-busca-input").value = "guns"; return buscarNoYoutube(); });
  await p.evaluate(() => document.querySelector("#youtube-resultados button").click());
  const v = await p.inputValue("#input-musica");
  return v === "Guns N' Roses & Cia" || v;
});
await teste("Manifest com ?bar= é aceito pelo navegador", async () => {
  const p = await abrir("index.html?bar=citta", "allow");
  await p.waitForFunction(() => document.querySelector('link[rel="manifest"]').href.startsWith("blob:"));
  const m = await (await p.context().newCDPSession(p)).send("Page.getAppManifest");
  return !m.errors.length && m.manifest.startUrl.endsWith("/index.html?bar=citta") || [m.errors, m.manifest];
});
console.log(`\n${ok} ok, ${falhas} falhas`);
await navegador.close(); servidor.close(); process.exit(falhas ? 1 : 0);
