// Convertitore, divisione dei canali e password per internet, contro server_finto.py. Archivio appena nato.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { browser, pagina, api, finche, lavoriFiniti, STUDIO } from "./studio.mjs";

let b;
before(async () => { b = await browser(); });
after(() => b?.close());
const puliti = (p) => assert.deepEqual(p.errori, [], "errori nel browser");

test("Converte due registrazioni e scarica il risultato", async () => {
  const p = await pagina(b); await p.vai("converti/1");
  const vai = p.locator(".pulsante.primo");
  assert.equal(await vai.isDisabled(), true, "senza file scelti non parte");
  const caselle = p.locator("table.elenco input[type=checkbox]"); await caselle.nth(0).check(); await caselle.nth(1).check();
  assert.equal(await vai.textContent(), "Converti 2 file");
  await p.getByLabel("Formato").selectOption("flac");
  assert.equal(await p.getByLabel("Qualità").isVisible(), false, "senza perdita non c'è qualità da scegliere");
  await vai.click(); await lavoriFiniti();
  await finche(async () => (await p.locator('a:text-is("Scarica")').count()) === 2, 8000, "due file pronti");
  const [f] = await Promise.all([p.waitForEvent("download"), p.locator('a:text-is("Scarica")').first().click()]);
  assert.match(f.suggestedFilename(), /\.flac$/);
  await p.foto("converti", { fullPage: true }); puliti(p);
});

test("Un file nuovo finisce nel progetto del convertitore", async () => {
  const p = await pagina(b); await p.vai("converti");
  await p.locator('input[type=file]').setInputFiles({ name: "nota vocale.mp3", mimeType: "audio/mpeg", buffer: Buffer.alloc(200000, 7) });
  await finche(async () => (await api("/progetti")).some((x) => x.nome === "Da convertire"), 8000, "progetto nato");
  await lavoriFiniti();
  await p.waitForSelector('td:has-text("nota vocale")'); puliti(p);
});

test("Divide i canali di una registrazione e lo stereo di una traccia", async () => {
  const p = await pagina(b), prima = (await api("/progetti/1/sorgenti")).length;
  await p.vai("progetto/1");
  await p.locator("tr, .sorgente").filter({ hasText: "Bis.wav" }).locator("button").last().click();
  await p.click('.menu >> text="Dividi i canali"'); await p.click('dialog >> text="Dividi"'); await lavoriFiniti();
  assert.equal((await api("/progetti/1/sorgenti")).length, prima + 2);
  await p.waitForSelector("text=/Bis.*destra/"); puliti(p);
  const brano = (await api("/progetti/1/brani")).find((x) => x.nome === "Strada di polvere").id, t = (await api(`/brani/${brano}`)).tracce.find((x) => x.canali === 2);
  await api("/lavori", "POST", { tipo: "dividi_stereo", traccia_id: t.id }); await lavoriFiniti();
  const nomi = (await api(`/brani/${brano}`)).tracce.map((x) => x.nome);
  assert.ok(nomi.includes(`${t.nome}, sinistra`) && nomi.includes(`${t.nome}, destra`), nomi.join());
});

test("Password per internet: si imposta, si cambia, si toglie; mai restituita", async () => {
  const p = await pagina(b); await p.vai("impostazioni");
  const uno = p.getByLabel("Password nuova"), due = p.getByLabel("Ancora la password");
  await uno.fill("frase lunga di prova 1"); await due.fill("frase lunga diversa 2"); await p.click('text="Imposta la password"');
  await p.waitForSelector('.avviso:has-text("diverse")'); assert.equal((await api("/accesso")).nome, null);
  await due.fill("frase lunga di prova 1"); await p.click('text="Imposta la password"');
  await p.waitForSelector('text="Cambia la password"');
  const r = await (await fetch(`${STUDIO}/api/accesso`)).text(); assert.ok(r.includes("admin") && !r.includes("frase") && !r.includes("impronta"));
  await p.click('text="Chiudi l\'accesso da internet"'); await p.click('dialog .pericolo');
  await p.waitForSelector('text="Imposta la password"'); assert.equal((await api("/accesso")).nome, null);
  puliti(p);
});

test("Il file appena caricato resta scelto; dopo la conversione il pulsante si spegne", async () => {
  const p = await pagina(b); await p.vai("converti");
  await p.locator("input[type=file]").setInputFiles({ name: "scelta.mp3", mimeType: "audio/mpeg", buffer: Buffer.alloc(210000, 9) });
  const casella = p.getByLabel("Scegli scelta.mp3"), vai = p.locator(".pulsante.primo"); await casella.waitFor();
  await finche(() => casella.isChecked(), 15000, "scelto da solo"); assert.equal(await p.locator(".invii .invio").count(), 0);
  const prima = (await api("/lavori?limite=200")).filter((x) => x.tipo === "converti").length;
  await vai.click(); await finche(async () => (await api("/lavori?limite=200")).filter((x) => x.tipo === "converti").length === prima + 1, 8000, "una conversione");
  await finche(() => vai.isDisabled(), 5000, "pulsante spento"); await p.waitForTimeout(400); assert.equal(await vai.isDisabled(), true);
  puliti(p);
});
