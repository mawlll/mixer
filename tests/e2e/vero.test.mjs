// Percorso intero sullo studio VERO acceso, su un brano già pronto: progetto, banco, anteprima, modifica, salva, rendi, confronto.
// Lascia nel brano una versione «Ritocco di prova» con la sua resa: finita la prova la sposta nel cestino (TIENI=1 la lascia).
//   Attenzione: il salvataggio di prova entra nel «gusto» (volume -2 dB sul primo canale). Se il gusto è già in uso, provare su una copia.
//   PLAYWRIGHT=... STUDIO=http://127.0.0.1:28484 PROGETTO=1 BRANO=1 node --test tests/e2e/vero.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
process.env.STUDIO ??= "http://127.0.0.1:28484";
process.env.FOTO ??= fileURLToPath(new URL("./schermate/", import.meta.url));
const { browser, pagina, api, finche } = await import("./studio.mjs");
const progetto = Number(process.env.PROGETTO ?? 1), brano = Number(process.env.BRANO ?? 1), NOME = "Ritocco di prova";
let b, nuova;
before(async () => { b = await browser(); });
after(async () => { if (nuova && !process.env.TIENI) await api(`/versioni/${nuova}`, "DELETE"); await b?.close(); });

test("progetto, banco, anteprima, modifica, salva, rendi, confronto: nessun errore", { timeout: 600000 }, async () => {
  const p = await pagina(b);
  await p.addInitScript(() => {
    const vero = EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener = function (n, ...r) { if (n === "livelli" || (n === "errore" && this.constructor.name === "Anteprima")) window.__audio = this; return vero.call(this, n, ...r); };
  });
  await p.vai(""); await p.waitForTimeout(500); await p.foto("1_progetti");
  await p.vai(`progetto/${progetto}`); await p.waitForTimeout(800); await p.foto("2_progetto", { fullPage: true });
  const lunga = (await api(`/progetti/${progetto}/sorgenti`))[0];
  await p.vai(`taglia/${lunga.id}`); await p.waitForTimeout(2500); await p.foto("3_taglia");
  const automatica = (await api(`/brani/${brano}/versioni`)).find((v) => v.origine === "auto");
  await p.vai(`banco/${brano}/${automatica.id}`); await p.waitForSelector(".canale");
  await p.click(".suona"); await p.waitForFunction(() => window.__audio?.suona && window.__audio.livelli, null, { timeout: 60000 }); await p.waitForTimeout(3000);
  const livello = (i) => p.evaluate(async (i) => { const a = window.__audio, v = []; await new Promise((f) => { const g = () => { v.push(a.livelli[i * 4 + 2] ** 2); if (v.length > 40) { a.removeEventListener("livelli", g); f(); } }; a.addEventListener("livelli", g); }); return 10 * Math.log10(v.reduce((x, y) => x + y, 0) / v.length + 1e-12); }, i);
  // ultimo ingresso del misuratore = master
  const ingressi = await p.evaluate(() => window.__audio.livelli.length / 4); assert.ok(await livello(ingressi - 1) > -40, "l'anteprima suona davvero al master");
  await p.foto("4_banco_suona");
  // si ritocca il primo canale che suona
  const c = p.locator(".canale:not(.zitto)").first(), v = c.locator("input.valore").last(), db = Number((await v.inputValue()).replace(",", ".").replace("−", "-"));
  await v.click(); await v.fill(String(db - 2).replace(".", ",")); await v.press("Enter"); await p.waitForTimeout(500);
  assert.equal(await p.locator(".sporco").textContent(), "Non salvata");
  await p.keyboard.press("Control+s"); await p.fill("dialog input", NOME); await p.keyboard.press("Enter");
  await p.waitForFunction(() => document.querySelector(".sporco").textContent === "");
  nuova = (await api(`/brani/${brano}/versioni`)).find((x) => x.nome === NOME).id;
  await p.click(".suona"); await p.locator('button:has-text("Rendi")').first().click();
  const resa = await finche(async () => (await api(`/versioni/${nuova}`)).rese.find((r) => r.ascolto), 300000, "resa");
  assert.ok(resa.misure.picco_vero_db <= -0.9, `picco vero ${resa.misure.picco_vero_db}`);
  await p.waitForTimeout(800); await p.foto("5_banco_reso");
  await p.vai(`confronto/${brano}`); await p.waitForFunction(() => !document.querySelector(".suona").disabled, null, { timeout: 60000 });
  await p.click(".suona"); await p.waitForTimeout(1500); await p.keyboard.press("b"); await p.waitForTimeout(1500);
  assert.equal(await p.locator('.chiama[aria-pressed="true"]').textContent(), "B");
  await p.foto("6_confronto"); await p.locator('text="Perché suona così"').first().click(); await p.waitForTimeout(300); await p.foto("7_motivi", { fullPage: true });
  await p.vai("lavori"); await p.waitForTimeout(400); await p.foto("8_lavori"); await p.vai("impostazioni"); await p.waitForTimeout(400); await p.foto("9_impostazioni");
  assert.deepEqual(p.errori, []); await p.context().close();
});

test("telefono, 390 px: banco e confronto senza scorrimento laterale", async () => {
  const p = await pagina(b, { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  for (const [via, nome] of [[`progetto/${progetto}`, "telefono_progetto"], [`banco/${brano}`, "telefono_banco"], [`confronto/${brano}`, "telefono_confronto"]]) {
    await p.vai(via); await p.waitForTimeout(1500); assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), via); await p.foto(nome);
  }
  assert.deepEqual(p.errori, []); await p.context().close();
});
