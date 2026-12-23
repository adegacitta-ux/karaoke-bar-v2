import { initializeTestEnvironment, assertSucceeds, assertFails } from "@firebase/rules-unit-testing";
import { readFileSync } from "node:fs";
import { ref, set, get, remove, update } from "firebase/database";
const rules = readFileSync(new URL("../../database.rules.json", import.meta.url),"utf8");
const env = await initializeTestEnvironment({ projectId:"demo-karaoke", database:{ rules, host:"127.0.0.1", port:9000 }});
const B="bares/citta";
await env.withSecurityRulesDisabled(async c=>{ await set(ref(c.database(),B),{
  config:{adminEmail:"dj@karaokedocitta.com",nome:"X"},
  admins:{"adegacitta@gmail,com":true},
  karaoke:{apresentacaoAtual:{nome:"Ana"},fila:{1797000000001:{nome:"Beto",musica:"M",deviceId:"d",timestamp:1,timestampFila:1,vezesCantadas:0,criadoPor:"uid-b"}}}
});});
const db = (uid,token)=> uid? env.authenticatedContext(uid,token).database() : env.unauthenticatedContext().database();
const dj = db("dj",{email:"dj@karaokedocitta.com"});
const google = db("g1",{email:"adegacitta@gmail.com",email_verified:true,firebase:{sign_in_provider:"google.com"}});
const googleMaiusc = db("g1b",{email:"AdegaCitta@gmail.com",email_verified:true});
const googleNaoVerif = db("g2",{email:"adegacitta@gmail.com",email_verified:false});
const outro = db("g3",{email:"outra@gmail.com",email_verified:true});
const anon = db("uid-a",{});
const ninguem = db(null);
let ok=0, bad=0;
async function t(nome, p, esperado){ try{ await (esperado?assertSucceeds(p):assertFails(p)); ok++; console.log("ok  ",nome);}catch(e){bad++; console.log("FALHA",nome,e.message);} }
const pedido = u=>({nome:"Ana",musica:"M",deviceId:"d",timestamp:Date.now(),timestampFila:Date.now(),vezesCantadas:0,criadoPor:u});
await t("DJ senha grava manualFechada", set(ref(dj,B+"/karaoke/manualFechada"),false), true);
await t("Google da lista grava manualFechada", set(ref(google,B+"/karaoke/manualFechada"),false), true);
await t("Google da lista com maiúsculas grava", set(ref(googleMaiusc,B+"/karaoke/manualFechada"),false), true);
await t("Google NÃO verificado não grava", set(ref(googleNaoVerif,B+"/karaoke/manualFechada"),false), false);
await t("Google fora da lista não grava", set(ref(outro,B+"/karaoke/manualFechada"),false), false);
await t("Anônimo não grava config da noite", set(ref(anon,B+"/karaoke/manualFechada"),false), false);
await t("Google da lista edita pedido de outro", set(ref(google,B+"/karaoke/fila/1797000000001/vezesCantadas"),1), true);
await t("Google fora da lista não edita pedido de outro", set(ref(outro,B+"/karaoke/fila/1797000000001/vezesCantadas"),2), false);
await t("Google da lista cria pedido com criadoPor de outro", set(ref(google,B+"/karaoke/fila/1797000000009"),pedido("uid-x")), true);
await t("Anônimo não cria pedido em nome de outro", set(ref(anon,B+"/karaoke/fila/1797000000008"),pedido("uid-x")), false);
await t("Anônimo lê a fila", get(ref(anon,B+"/karaoke/fila")), true);
await t("Anônimo lê config", get(ref(anon,B+"/config")), true);
await t("Anônimo NÃO lê lista de admins", get(ref(anon,B+"/admins")), false);
await t("Google fora da lista NÃO lê lista toda", get(ref(outro,B+"/admins")), false);
await t("Google da lista lê a própria entrada", get(ref(google,B+"/admins/adegacitta@gmail,com")), true);
await t("Google fora da lista lê só a própria (vazia)", get(ref(outro,B+"/admins/outra@gmail,com")), true);
await t("Google fora da lista NÃO lê entrada de outro", get(ref(outro,B+"/admins/adegacitta@gmail,com")), false);
await t("Ninguém grava na lista de admins (nem admin)", set(ref(google,B+"/admins/outra@gmail,com"),true), false);
await t("Sem login não grava", set(ref(ninguem,B+"/karaoke/manualFechada"),true), false);
await t("Google da lista avalia (próprio uid)", set(ref(google,B+"/karaoke/apresentacaoAtual/avaliacoes/g1"),5), true);
// anônimo cria pedido próprio depende da hora (12h-23h BRT)
const h=(new Date().getUTCHours()+21)%24; const dentro = h>=12 && h<23;
await t(`Anônimo cria pedido próprio (hora BRT ${h}, esperado ${dentro})`, set(ref(anon,B+"/karaoke/fila/1797000000007"),pedido("uid-a")), dentro);
await env.withSecurityRulesDisabled(async c=>{ await set(ref(c.database(),B+"/karaoke/fila/1797000000006"),pedido("uid-a")); });
await t("Anônimo cancela o próprio pedido", remove(ref(anon,B+"/karaoke/fila/1797000000006")), true);
await t("Anônimo NÃO cancela pedido de outro", remove(ref(anon,B+"/karaoke/fila/1797000000001")), false);

// --- Validação de campos: mesmas regras, sem a janela 12h–23h, pra não depender da hora do teste ---
const JANELA = " && (now - 10800000) % 86400000 >= 43200000 && (now - 10800000) % 86400000 < 82800000";
if (!rules.includes(JANELA)) throw new Error("A janela de horário mudou em database.rules.json; atualize este teste.");
const env2 = await initializeTestEnvironment({ projectId:"demo-karaoke-24h", database:{ rules: rules.replace(JANELA,""), host:"127.0.0.1", port:9000 }});
const semear = apresentacao => env2.withSecurityRulesDisabled(c=>set(ref(c.database(),B),{
  config:{adminEmail:"dj@karaokedocitta.com"},
  karaoke:{ fila:{1797000000001:pedido("uid-b"),1797000000002:pedido("uid-b")}, dispositivosBloqueados:{bloqueado:true}, ...(apresentacao?{apresentacaoAtual:apresentacao}:{}) }
}));
await semear();
const dj2 = env2.authenticatedContext("dj",{email:"dj@karaokedocitta.com"}).database();
const a2 = env2.authenticatedContext("uid-a",{}).database();
const criar = (id,extra={})=>set(ref(a2,B+"/karaoke/fila/"+id),{...pedido("uid-a"),...extra});
await t("Cliente cria pedido normal", criar("1797000000010"), true);
await t("Cliente NÃO cria pedido com HTML no deviceId", criar("1797000000011",{deviceId:'"><img src=x onerror=alert(1)>'}), false);
await t("Cliente NÃO cria pedido com aspas no link do YouTube", criar("1797000000012",{youtubeUrl:'https://youtube.com/" onmouseover="alert(1)'}), false);
await t("Cliente cria pedido com link normal do YouTube", criar("1797000000013",{youtubeUrl:"https://www.youtube.com/watch?v=abc_-1&t=2"}), true);
await t("Cliente NÃO cria pedido com id que não é número", criar("abc"), false);
await t("Cliente NÃO cria pedido de aparelho bloqueado", criar("1797000000014",{deviceId:"bloqueado"}), false);
await t("Cliente NÃO cria pedido já com ajuste de ordem do DJ", criar("1797000000015",{antesDe:"1797000000001",ajusteDJEm:Date.now()}), false);
await t("DJ sobe pedido (antesDe)", update(ref(dj2,B+"/karaoke/fila/1797000000002"),{antesDe:"1797000000001",depoisDe:null,ajusteDJEm:Date.now()}), true);
await t("DJ desce pedido (depoisDe)", update(ref(dj2,B+"/karaoke/fila/1797000000001"),{antesDe:null,depoisDe:"1797000000002",ajusteDJEm:Date.now()}), true);
await t("Anônimo NÃO grava em bar inexistente", set(ref(a2,"bares/naoexiste/karaoke/lixo"),{x:1}), false);
await t("Voto sem ninguém no palco é negado", set(ref(a2,B+"/karaoke/apresentacaoAtual/avaliacoes/uid-a"),5), false);
await semear({nome:"Ana",musica:"M",id:1797000000009});
await t("Voto com alguém no palco é aceito", set(ref(a2,B+"/karaoke/apresentacaoAtual/avaliacoes/uid-a"),5), true);
console.log(`\n${ok} ok, ${bad} falhas`); await env.cleanup(); await env2.cleanup(); process.exit(bad?1:0);
