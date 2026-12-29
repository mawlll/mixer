// Pagina Registra col ponte vero sopra una scheda finta (tests/ponte_finto): si accende dentro lo stesso contenitore di server_finto.py.
//   PONTE="docker exec -d <contenitore> env PYTHONPATH=tests/ponte_finto PONTE_REGISTRAZIONI=/tmp/reg python ponte/ponte.py --studio http://127.0.0.1:8000"
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execSync } from "node:child_process";
import { browser, pagina, api, finche, lavoriFiniti } from "./studio.mjs";

let b;
before(async () => { b = await browser(); });
after(() => b?.close());

test("ponte spento, poi acceso: livelli, registrazione, ascolto di un mix, file nel progetto", async () => {
  const brano = (await api("/progetti/1/brani")).find((x) => x.nome === "Strada di polvere").id;
  await api("/lavori", "POST", { tipo: "rendi", versione_id: (await api(`/brani/${brano}/versioni`))[0].id }); await lavoriFiniti();
  const p = await pagina(b); p.setDefaultTimeout(8000); await p.vai("registra/1");
  await p.waitForSelector(".comando"); await p.foto("registra_spento");
  execSync(process.env.PONTE);
  await p.waitForSelector(".ingresso"); assert.equal(await p.locator(".ingresso").count(), 8);
  for (const c of [3, 8]) await p.getByLabel(`Ingresso ${c}`).check();
  await p.click('text="Prova i livelli"'); await p.waitForSelector('text="Chiudi i livelli"');
  await finche(async () => /dB/.test(await p.locator(".ingresso .num").nth(7).textContent()), 5000, "livello");
  assert.equal(await p.locator(".ingresso .num").nth(7).textContent(), "−1,9 dB");
  const prima = (await api("/progetti/1/sorgenti")).length;
  await p.click('text="Chiudi i livelli"'); await p.waitForSelector('text="Prova i livelli"');
  await p.getByLabel("Ascolta mentre registri").selectOption({ index: 1 });
  await p.getByLabel("Nome della registrazione").fill("Voce nuova"); await p.click('text="Registra" >> nth=-1');
  await p.waitForSelector(".ora-presa.accesa"); await p.waitForTimeout(1500);
  assert.match(await p.locator(".registra [role=status]").textContent(), /3 ingressi.*Ritardo tolto: 10,0 ms/); await p.foto("registra_va", { fullPage: true });
  await p.click('text="Ferma e salva"');
  await finche(async () => (await api("/progetti/1/sorgenti")).length === prima + 1, 10000, "file nel progetto"); await lavoriFiniti();
  assert.ok((await api("/progetti/1/sorgenti")).some((x) => x.nome === "Voce nuova.wav"));
  await p.waitForSelector('.avviso:has-text("nel progetto")');
  assert.deepEqual(p.errori, []);
  const t = await pagina(b, { viewport: { width: 390, height: 844 } }); await t.vai("registra/1"); await t.waitForSelector(".ingresso");
  assert.ok(await t.evaluate(() => document.documentElement.scrollWidth) <= 390); await t.foto("registra_390"); 
});

test("tempo possibile e buchi a fine presa (stato del ponte finto)", async () => {
  const p = await pagina(b); p.setDefaultTimeout(8000);
  const stato = { schede: [{ id: 0, nome: "Finta", modo: "ASIO", ingressi: 8, uscite: 2, freq: [48000], freq_propria: 48000 }], fatto: 0, errore: null, invio: null, presa: null, ferme: [], libero: 100e9, ultima: null };
  await p.route("**/api/ponte", (r) => r.fulfill({ json: { casa: true, vivo: true, in_attesa: null, stato } }));
  await p.vai("registra/1"); const spazio = p.locator(".registra .spazio"), dice = (re) => finche(async () => re.test(await spazio.textContent()), 5000, String(re));
  await dice(/per 8 h 17 min: lo studio prende file fino a 4 GB\.$/);
  for (let c = 2; c <= 8; c++) await p.getByLabel(`Ingresso ${c}`).check();
  await dice(/per 62 min: lo studio/); assert.ok(!(await spazio.getAttribute("class")).includes("attenzione"));
  stato.libero = 1.8e9; await dice(/per 26 min: poi il disco è pieno\. Libera spazio/); assert.ok((await spazio.getAttribute("class")).includes("attenzione"));
  stato.ultima = { nome: "Sala", persi: 2, buchi: [12.3, 75], buchi_mix: 1 };
  await finche(async () => (await p.locator(".registra .buchi").textContent()) === "«Sala» ha 2 buchi, a 0:12,3; 1:15,0. Mentre registravi «Sala» il mix in cuffia si è interrotto 1 volta.", 5000, "buchi");
  await p.foto("registra_spazio");
  stato.presa = { registra: true, secondi: 3000, freq: 48000, canali: [1, 2, 3, 4, 5, 6, 7, 8], livelli: Array(8).fill(0), persi: 0, buchi_mix: 0, ritardo_ms: 0, base_finita: false, guasto: null }; stato.libero = 100e9;
  await dice(/^Restano 12 min: lo studio .* Usa meno ingressi/); stato.presa.secondi = 4000; await dice(/^Oltre 4 GB/);
  delete stato.libero; stato.presa = null; await dice(/per 62 min/);          // ponte vecchio: non dice lo spazio
  assert.deepEqual(p.errori, []);
});

test("lo stesso errore a un comando nuovo si rivede; uscendo la prova dei livelli si chiude", async () => {
  const p = await pagina(b); p.setDefaultTimeout(8000);
  const stato = { schede: [{ id: 0, nome: "Finta", modo: "ASIO", ingressi: 2, uscite: 2, freq: [48000], freq_propria: 48000 }], fatto: 0, errore: null, invio: null, presa: null, ferme: [], libero: 100e9, ultima: null }, comandi = [];
  let attesa = null;
  await p.route("**/api/ponte", (r) => {
    if (r.request().method() === "POST") { const c = r.request().postDataJSON(); comandi.push(c.azione); if (attesa !== "tieni") { stato.fatto++; stato.errore = "la scheda è occupata"; } return r.fulfill({ json: { id: stato.fatto } }); }
    return r.fulfill({ json: { casa: true, vivo: true, in_attesa: attesa === "tieni" && comandi.at(-1) === "prova" ? "prova" : null, stato } });
  });
  await p.vai("registra/1");
  for (let i = 0; i < 2; i++) { await p.click('text="Prova i livelli"'); await p.waitForSelector(".avviso.errore"); await p.click('[aria-label="Chiudi avviso"]'); await p.waitForTimeout(1200); assert.equal(await p.locator(".avviso.errore").count(), 0); }
  attesa = "tieni"; stato.errore = null; await p.click('text="Prova i livelli"'); await p.waitForSelector("text=Apro la scheda");
  await p.evaluate(() => { location.hash = "#/"; }); await finche(() => comandi.at(-1) === "ferma", 5000, "ferma");
  assert.deepEqual(p.errori, []); await p.context().close();
});
