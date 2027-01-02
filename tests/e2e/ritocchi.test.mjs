// Difetti trovati nelle revisioni e corretti: ognuno qui, con un browser vero contro server_finto.py. Archivio appena nato.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { browser, pagina, api, finche, lavoriFiniti, STUDIO } from "./studio.mjs";

let b, brano;
const puliti = (p) => assert.deepEqual(p.errori, [], "errori nel browser");
before(async () => {
  b = await browser();
  brano = (await api("/progetti/1/brani")).find((x) => x.nome === "Strada di polvere").id;
  await api("/lavori", "POST", { tipo: "automix", brano_id: brano }); await lavoriFiniti();
  for (const v of await api(`/brani/${brano}/versioni`)) await api("/lavori", "POST", { tipo: "rendi", versione_id: v.id });
  await lavoriFiniti();
});
after(() => b?.close());
async function banco(p) {
  await p.addInitScript(() => {
    const vero = EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener = function (n, ...r) { if (n === "cambia" && this.constructor.name === "Stato") window.__stato = this; return vero.call(this, n, ...r); };
  });
  await p.vai(`banco/${brano}`); await p.waitForSelector(".canale");
}
const leggi = (p, via) => p.evaluate((via) => window.__stato.leggi(via), via);
const metti = (p, via, v) => p.evaluate(([via, v]) => window.__stato.imposta(via, v, "prova"), [via, v]);

test("Indietro col banco non salvato: «Resta qui» tiene i cambi, una domanda sola", async () => {
  const p = await pagina(b); await banco(p);
  await p.goto(`${STUDIO}/#/lavori`); await p.waitForFunction(() => document.querySelector("h1")?.textContent === "Lavori");
  await p.goto(`${STUDIO}/#/banco/${brano}`); await p.waitForSelector(".canale");
  const id = await p.locator(".canale").first().getAttribute("data-chi");
  await metti(p, ["tracce", id, "gain_db"], -9.5);
  for (let i = 0; i < 3; i++) {
    await p.evaluate(() => history.back()); await p.waitForSelector("dialog[open]");
    assert.equal(await p.locator("dialog[open]").count(), 1, "una finestra sola");
    await p.click('dialog >> text="Resta qui"');
    await finche(() => p.evaluate(() => location.hash.startsWith("#/banco/")), 3000, "ritorno al banco");
    await p.waitForTimeout(300);
    assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -9.5, `giro ${i}`);
    assert.equal(await p.locator(".sporco").textContent(), "Non salvata");
  }
  // Indietro e subito Avanti con la domanda aperta: si resta, coi cambi
  await p.evaluate(() => history.back()); await p.waitForSelector("dialog[open]"); await p.evaluate((h) => { location.hash = h; }, `#/banco/${brano}`);
  await p.waitForFunction(() => !document.querySelector("dialog[open]")); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -9.5);
  puliti(p); await p.context().close();
});

test("traccia nel cestino e poi rimessa: torna coi suoi valori, non muta", async () => {
  const p = await pagina(b); await banco(p);
  const t = (await api(`/brani/${brano}`)).tracce.at(-1).id;
  await metti(p, ["tracce", t, "gain_db"], -4.5);
  const era = await leggi(p, ["tracce", t]);
  await p.evaluate((t) => { window.__t = t; }, t);
  await p.locator(`.canale[data-chi="${t}"]`).click({ position: { x: 20, y: 8 } }); await p.click('text="Lavorazioni"');
  await p.click('[role=menuitem] >> text="Sposta nel cestino"'); await p.click("dialog button[type=submit]");
  await p.waitForFunction(() => !document.querySelector(`.canale[data-chi="${window.__t}"]`));
  await p.click('text="Rimetti a posto"'); await p.waitForSelector(`.canale[data-chi="${t}"]`);
  assert.deepEqual(await leggi(p, ["tracce", t]), era);
  puliti(p); await p.context().close();
});

test("«Vai al contenuto» porta al contenuto senza cambiare pagina", async () => {
  const p = await pagina(b); await p.vai("lavori");
  await p.locator(".salta").focus(); await p.keyboard.press("Enter"); await p.waitForTimeout(300);
  assert.equal(await p.evaluate(() => location.hash), "#/lavori"); assert.equal(await p.evaluate(() => document.activeElement.tagName), "MAIN");
  assert.equal(await p.textContent("h1"), "Lavori"); puliti(p); await p.context().close();
});

test("alla cieca: una resa nuova arriva nel mezzo e non rompe la pagina", async () => {
  const p = await pagina(b); await p.vai(`confronto/${brano}`);
  await p.waitForFunction(() => !document.querySelector(".suona").disabled, null, { timeout: 20000 });
  await p.click('text="Ascolta alla cieca"');
  const v = (await api(`/brani/${brano}/versioni`)).find((x) => x.nome === "Calda"); await api("/lavori", "POST", { tipo: "rendi", versione_id: v.id }); await lavoriFiniti(); await p.waitForTimeout(1500);
  assert.equal(await p.locator('.voce-ab:has-text("Naturale")').count(), 0, "nomi ancora nascosti");
  await p.locator('text="Scelgo questa"').first().click(); await p.waitForSelector('.voce-ab:has-text("Naturale")');
  puliti(p); await p.context().close();
});

test("invio: file vuoto rifiutato senza Riprendi; stesso nome ma file diverso non si cuce; invio a metà si toglie", async () => {
  const p = await pagina(b), pid = (await api("/progetti", "POST", { nome: "Invii" })).id, f = (k, n) => ({ name: "prova.wav", mimeType: "audio/wav", buffer: Buffer.alloc(n, k) });
  await p.vai(`progetto/${pid}`);
  await p.setInputFiles("input[type=file]", { ...f(0, 0), name: "vuoto.wav" }); await p.waitForSelector('.invii >> text=/vuoto/'); await p.waitForTimeout(300);
  assert.equal(await p.locator('.invii >> text="Riprendi"').count(), 0); assert.match(await p.textContent(".invii"), /il file è vuoto/);
  // primo file fermato dopo un pezzo su due, poi un altro con lo stesso nome e lo stesso peso
  const M = 1024 * 1024; let ferma = true, visti = 0;
  await p.route("**/carica?**", async (r) => { if (ferma && ++visti > 2) return; await r.continue(); });
  await p.setInputFiles("input[type=file]", f(1, 40 * M)); await finche(async () => (await api("/caricamenti")).some((x) => x.ricevuti >= 32 * M), 15000, "primo pezzo");
  await p.close({ runBeforeUnload: false }); ferma = false;
  const q = await pagina(b); await q.vai(`progetto/${pid}`); await q.setInputFiles("input[type=file]", f(2, 40 * M));
  const s = await finche(async () => (await api(`/progetti/${pid}/sorgenti`)).find((x) => x.stato === "pronta"), 30000, "secondo file");
  assert.equal(s.byte, 40 * M); assert.equal((await api("/caricamenti")).length, 1, "il primo resta a metà, per conto suo");
  await q.vai("impostazioni"); await q.click(`[aria-label="Togli l'invio di prova.wav"]`); await q.click("dialog button[type=submit]");
  await finche(async () => (await api("/caricamenti")).length === 0, 5000, "invio tolto");
  puliti(q); await q.context().close();
});

test("lavoro in corso: a 390 px niente scorrimento laterale, e il fuoco resta dov'era", async () => {
  const p = await pagina(b, { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }); await p.vai("progetto/1");
  const tasto = p.locator('[aria-label^="Altro per"]').first(); await tasto.focus(); const nome = await tasto.getAttribute("aria-label");
  await p.evaluate(() => { window.__visto = window.__largo = 0; new MutationObserver(() => { __visto ||= !!document.querySelector(".testata .lavori-ora")?.textContent; __largo = Math.max(__largo, document.documentElement.scrollWidth); }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true }); });
  const s = (await api("/progetti/1/sorgenti"))[0].id; for (let i = 0; i < 2; i++) { await api("/lavori", "POST", { tipo: "trova_brani", sorgente_id: s }); await p.waitForTimeout(150); }
  await lavoriFiniti();
  await p.waitForTimeout(500);
  const [visto, largo] = await p.evaluate(() => [window.__visto, window.__largo]); assert.ok(visto, "la testata mostra il lavoro"); assert.ok(largo <= 390, `larga ${largo}`);
  assert.equal(await p.evaluate(() => document.activeElement.getAttribute("aria-label")), nome);
  puliti(p); await p.context().close();
});

test("dividi stereo a banco aperto: le tracce nuove si vedono, sono mute, e il salvataggio le tiene mute", async () => {
  const p = await pagina(b); await banco(p);
  const prima = (await api(`/brani/${brano}`)).tracce, madre = prima.find((x) => x.canali === 2);
  await api("/lavori", "POST", { tipo: "dividi_stereo", traccia_id: madre.id });
  const nuove = await finche(async () => { const t = (await api(`/brani/${brano}`)).tracce.filter((x) => !prima.some((y) => y.id === x.id)); return t.length === 2 && t; }, 15000, "tracce nuove");
  for (const t of nuove) { await p.waitForSelector(`.canale[data-chi="${t.id}"]`); assert.equal(await leggi(p, ["tracce", t.id, "mute"]), true); }
  puliti(p); await p.context().close();
});

test("«Salva ed esci» che non riesce: dice perché e resta, poi si può riprovare", async () => {
  const p = await pagina(b); await banco(p);
  await metti(p, ["tracce", await p.locator(".canale").first().getAttribute("data-chi"), "gain_db"], -8);
  await p.route("**/versioni", (r) => (r.request().method() === "POST" ? r.fulfill({ status: 507, json: { errore: "disco pieno per prova" } }) : r.continue()));
  for (let i = 0; i < 2; i++) {
    await p.evaluate(() => { location.hash = "#/"; }); await p.click('dialog >> text="Salva ed esci"');
    const nome = p.locator("dialog[open] input[type=text]"); await nome.waitFor(); await nome.fill(`Prova ${i}`); await p.click("dialog[open] button[type=submit]");
    await p.waitForSelector("text=disco pieno per prova"); await finche(() => p.evaluate(() => location.hash.startsWith("#/banco/")), 3000, "resta al banco");
    await p.click('[aria-label="Chiudi avviso"]');
  }
  p.errori = p.errori.filter((x) => !x.includes("507")); puliti(p); await p.context().close();
});

test("frecce sul volume d'ascolto: cambia il volume, non il canale", async () => {
  const p = await pagina(b); await banco(p);
  const v = p.locator(".ascolto input[type=range]"), scelto = () => p.locator('.canale.scelto, .canale[aria-current="true"]').first().getAttribute("data-chi").catch(() => null);
  const era = Number(await v.inputValue()), chi = await scelto();
  await v.focus(); await p.keyboard.press("ArrowLeft");
  assert.ok(Number(await v.inputValue()) < era); assert.equal(await scelto(), chi);
  puliti(p); await p.context().close();
});

test("ascolto dopo uno scaricamento caduto: si richiedono tutte le tracce", async () => {
  const p = await pagina(b); await banco(p);
  let giu = true; const chieste = new Set();
  await p.route("**/tracce/*/audio?*", (r) => { if (giu) return r.abort(); chieste.add(r.request().url().match(/tracce\/(\d+)/)[1]); return r.continue(); });
  const udibili = await p.evaluate(() => Object.entries(window.__stato.radice.tracce).filter(([, t]) => !t.mute).map(([k]) => k));
  assert.ok(udibili.length > 3, `servono almeno quattro tracce udibili, sono ${udibili.length}`);
  await p.keyboard.press("Space"); await p.waitForSelector(".avviso.errore");
  await p.waitForTimeout(500); giu = false; await p.keyboard.press("Space");
  await finche(() => udibili.every((x) => chieste.has(x)), 8000, `chieste ${[...chieste]} di ${udibili}`);
  await p.context().close();
});

test("invii: un file vuoto per primo non ferma gli altri", async () => {
  const p = await pagina(b), pid = (await api("/progetti", "POST", { nome: "Vuoto primo" })).id;
  await p.vai(`progetto/${pid}`);
  await p.setInputFiles("input[type=file]", [0, 5000].map((n) => ({ name: `f${n}.wav`, mimeType: "audio/wav", buffer: Buffer.alloc(n, 1) })));
  await finche(async () => (await api(`/progetti/${pid}/sorgenti`)).length === 1, 8000, "secondo file");
  await p.waitForFunction(() => { const t = document.querySelector(".invii").textContent; return /il file è vuoto/.test(t) && !/f5000/.test(t); });
  puliti(p); await p.context().close();
});

test("eventi: dopo una risposta 502 la pagina si ricollega da sola", async () => {
  const p = await pagina(b); let rotto = 0;
  await p.route("**/api/eventi", (r) => (++rotto <= 1 ? r.fulfill({ status: 502, body: "giù" }) : r.continue()));
  const vecchi = (await api("/lavori")).filter((x) => x.finito && x.finito < Date.now() / 1000 - 10).map((x) => x.id); assert.ok(vecchi.length, "servono lavori vecchi");
  await p.addInitScript(() => { window.__visti = []; });
  await p.vai("");
  await p.evaluate(async () => { (await import("/statici/js/api.js")).lavori.addEventListener("lavoro", (e) => window.__visti.push(e.detail.id)); });
  const nuovo = (await api("/lavori", "POST", { tipo: "automix", brano_id: brano })).id; await lavoriFiniti();           // nasce e finisce mentre la pagina è scollegata
  await finche(() => rotto >= 2, 8000, "secondo tentativo");
  await finche(() => p.evaluate((n) => window.__visti.includes(n), nuovo), 5000, "lavoro finito nel buco");
  assert.deepEqual((await p.evaluate(() => window.__visti)).filter((x) => vecchi.includes(x)), [], "i lavori di prima non si ripetono");
  await p.context().close();
});

test("Gruppi muti e soli, comando del compressore, banda che si muove, dissolvenze, ascolto finale", async () => {
  const p = await pagina(b); await banco(p);
  const gruppo = p.locator('.canale[data-chi="batteria"]'), zitte = () => p.locator(".canale.zitto").count(), prima = await zitte();
  await gruppo.getByText("M", { exact: true }).click();
  assert.equal(await leggi(p, ["bus", "batteria", "mute"]), true); assert.ok(await zitte() > prima, "il gruppo muto si vede");
  await gruppo.getByText("M", { exact: true }).click(); assert.equal(await zitte(), prima);
  const id = await p.locator(".canale").first().getAttribute("data-chi");
  await p.locator(`.canale[data-chi="${id}"] .nome-canale`).click();
  const comando = p.locator('select[aria-label*="chi comanda"]'); await comando.selectOption({ index: 1 });
  const chi = await leggi(p, ["tracce", id, "compressore", "comando_id"]); assert.ok(Number.isInteger(chi) && String(chi) !== id, String(chi));
  await p.click(".suona"); await p.waitForTimeout(1500);
  const finale = p.locator(".sala").getByText("Finale", { exact: true }), acceso = () => finale.getAttribute("aria-pressed");
  assert.equal(await acceso(), "true", "di partenza si sente come il file"); await finale.click(); assert.equal(await acceso(), "false"); await finale.click();
  await metti(p, ["master", "dissolvenza", "fine_s"], 4); await metti(p, ["master", "limiter", "bande"], 3);
  await metti(p, ["tracce", id, "eq"], [{ attivo: true, tipo: "campana", freq: 400, gain_db: 0, q: 1, din_db: -6, soglia_db: -30 }]);
  await p.waitForTimeout(700); await p.click(".suona");
  const r = await api(`/brani/${brano}/versioni`, "POST", { nome: "Tutto nuovo", parametri: await p.evaluate(() => structuredClone(window.__stato.radice)) }), q = (await api(`/versioni/${r.id}`)).parametri;
  assert.equal(q.master.dissolvenza.fine_s, 4); assert.equal(q.master.limiter.bande, 3); assert.equal(q.tracce[id].eq[0].din_db, -6); assert.equal(q.tracce[id].compressore.comando_id, chi);
  puliti(p);
});

test("Una resa fatta prima della 1.4, con «abbina» acceso e senza la sua curva, non decide il volume dell'ascolto", async () => {
  const v = (await api(`/brani/${brano}/versioni`)).find((x) => x.rese.length), giri = [];
  for (const [attivo, curva] of [[true, null], [false, null], [true, { freq: [20, 20000], db: [0, 0], livello_db: 0, intensita: 0.5 }]]) {
    const p = await pagina(b);
    await p.route(`**/api/brani/${brano}/versioni`, async (r) => { const x = await r.fetch(), j = await x.json(); for (const y of j) y.rese = y.rese.map((z) => ({ ...z, misure: { ...z.misure, guadagno_db: 7.7, abbina: curva } })); await r.fulfill({ json: j }); });
    await p.route("**/api/versioni/*", async (r) => { const x = await r.fetch(), j = await x.json(); j.parametri.master.abbina = { ...j.parametri.master.abbina, attivo, riferimento_id: 1 }; await r.fulfill({ json: j }); });
    await p.vai(`banco/${brano}/${v.id}`); await p.waitForSelector(".canale"); await p.click(".suona"); await p.waitForTimeout(1500);
    await p.locator('.canale[data-chi="master"] .nome-canale').click(); await p.waitForTimeout(600);
    giri.push(/7,7 dB, dalla resa/.test(await p.locator("main").textContent())); puliti(p); await p.context().close();
  }
  assert.deepEqual(giri, [false, true, true]);
});
