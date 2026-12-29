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
