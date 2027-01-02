// Scaletta del disco e copie di sicurezza, contro server_finto.py.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { browser, pagina, api, finche, lavoriFiniti } from "./studio.mjs";

let b, pr;
before(async () => { b = await browser(); await lavoriFiniti();
  for (const x of await api("/progetti")) { const p = await api(`/progetti/${x.id}`); if (p.brani.filter((y) => y.stato === "pronto" && y.n_versioni).length) { pr = p; break; } }
  assert.ok(pr, "serve un progetto con un mix"); });
after(() => b?.close());
const puliti = (p) => assert.deepEqual(p.errori, [], "errori nel browser");

test("Dal progetto al disco: pause, livelli, ordine salvato, file da scaricare", async () => {
  const p = await pagina(b); await p.vai(`progetto/${pr.id}`);
  await p.click('text="Prepara il disco"'); await p.waitForSelector("table.scaletta");
  const righe = p.locator("table.scaletta tbody tr"), quanti = await righe.count();
  assert.equal(quanti, pr.brani.filter((y) => y.stato === "pronto" && y.n_versioni).length);
  await p.getByLabel("Titolo").fill("Serata di prova");
  const livello = righe.first().getByLabel(/^Livello di/); await livello.fill("-40"); await livello.press("Tab");
  assert.equal(await livello.inputValue(), "-12", "oltre il limite si ferma al limite");
  await livello.fill("-1.5"); await livello.press("Tab");
  assert.equal(await righe.first().getByLabel(/^Secondi di pausa/).isDisabled(), true, "il primo brano non ha pausa prima");
  if (quanti > 1) { const primo = await righe.first().locator(".nome").textContent(); await righe.first().getByLabel(/^Sposta giù/).click(); assert.equal(await righe.nth(1).locator(".nome").textContent(), primo); }
  await finche(async () => (await api(`/progetti/${pr.id}`)).scaletta?.titolo === "Serata di prova", 5000, "salvata da sola");
  const s = (await api(`/progetti/${pr.id}`)).scaletta; assert.ok(s.brani.some((x) => x.guadagno_db === -1.5));
  await p.getByLabel("Formato").selectOption("flac");
  await p.click('.pulsante.primo:text-is("Crea il disco")'); await lavoriFiniti();
  const [f] = await Promise.all([p.waitForEvent("download"), p.locator('a:text-is("Scarica")').first().click()]);
  assert.equal(f.suggestedFilename(), "Serata di prova.zip");
  await p.vai("progetti"); await p.vai(`disco/${pr.id}`); assert.equal(await p.getByLabel("Titolo").inputValue(), "Serata di prova");
  await p.foto("disco", { fullPage: true }); puliti(p);
});

test("Togliere e rimettere un brano", async () => {
  const p = await pagina(b); await p.vai(`disco/${pr.id}`); await p.waitForSelector("table.scaletta");
  const righe = p.locator("table.scaletta tbody tr"), n = await righe.count();
  await righe.first().getByLabel(/dal disco$/).click();
  assert.equal(await righe.count(), n - 1);
  if (n === 1) assert.equal(await p.locator('.pulsante:text-is("Crea il disco")').isDisabled(), true);
  await p.locator('select[aria-label="Aggiungi un brano"]').selectOption({ index: 1 });
  assert.equal(await righe.count(), n); puliti(p);
});

test("Copie di sicurezza: una c'è già, un'altra si fa a mano", async () => {
  const p = await pagina(b); await p.vai("impostazioni");
  await p.click('text="Fai una copia adesso"'); await p.waitForSelector('.avviso:has-text("Copia fatta")');
  assert.ok((await api("/copie")).copie.length >= 1); assert.equal((await api("/copie")).errore, null);
  await p.foto("copie", { fullPage: true }); puliti(p);
});
