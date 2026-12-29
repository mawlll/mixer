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
