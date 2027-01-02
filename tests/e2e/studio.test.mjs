// Prove dell'interfaccia con un browser vero contro server_finto.py (acceso a parte, archivio appena nato). Lancio:
//   PLAYWRIGHT=... node --test tests/e2e/studio.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { browser, pagina, api, finche, lavoriFiniti, STUDIO } from "./studio.mjs";

let b, brano, stereo;
const puliti = (p) => assert.deepEqual(p.errori, [], "errori nel browser");
const PIANI = { concurrency: 3 };
before(async () => {
  b = await browser();
  const br = await api("/progetti/1/brani");
  brano = br.find((x) => x.nome === "Strada di polvere").id; stereo = br.find((x) => x.nome === "Bis dal vivo").id;
  await api("/lavori", "POST", { tipo: "automix", brano_id: brano });
  await lavoriFiniti();
  for (const v of await api(`/brani/${brano}/versioni`)) await api("/lavori", "POST", { tipo: "rendi", versione_id: v.id });
  await api("/lavori", "POST", { tipo: "trova_brani", sorgente_id: 1 });
  await lavoriFiniti();
});
after(() => b?.close());

/** Livello efficace di un canale del banco, dal misuratore vero (dB), mediato su mezzo secondo. */
const livello = (p, i) => p.evaluate(async (i) => {
  const a = window.__audio, v = [];
  await new Promise((f) => { const g = () => { v.push(a.livelli[i * 4 + 2] ** 2); if (v.length >= 42) { a.removeEventListener("livelli", g); f(); } }; a.addEventListener("livelli", g); });
  return 10 * Math.log10(v.reduce((x, y) => x + y, 0) / v.length + 1e-12);
}, i);
/** Apre il Banco e, dal modulo vero della pagina, tiene in mano stato e audio. */
async function banco(p, id = brano) {
  await p.addInitScript(() => {
    const vero = EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener = function (n, ...r) { if (n === "livelli" || (n === "errore" && this.constructor.name === "Anteprima")) window.__audio = this; if (n === "cambia" && this.constructor.name === "Stato") window.__stato = this; return vero.call(this, n, ...r); };
  });
  await p.vai(`banco/${id}`);
  await p.waitForSelector(".canale");
}
const suona = async (p) => { await p.click(".suona"); await p.waitForFunction(() => window.__audio.suona && window.__audio.livelli, null, { timeout: 15000 }); await p.waitForTimeout(400); };
const leggi = (p, via) => p.evaluate((via) => window.__stato.leggi(via), via);
const id1 = (p) => p.evaluate(() => Number(document.querySelector(".canale").dataset.chi));

test("ogni pagina si apre senza errori, a 1440 e a 390 px, senza scorrimento laterale", PIANI, async () => {
  await Promise.all([{}, { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }].map(async (o) => {
    const p = await pagina(b, o);
    for (const via of ["", "progetto/1", "taglia/1", `banco/${brano}`, `banco/${stereo}`, `confronto/${brano}`, "lavori", "impostazioni"]) {
      await p.vai(via); await p.waitForTimeout(500);
      const [w, v, titolo] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth, document.querySelector("h1")?.textContent]);
      assert.ok(w <= v, `${via}: pagina larga ${w} su ${v}`); assert.ok(titolo && titolo !== "La pagina non si apre", `${via}: ${titolo}`);
    }
    puliti(p); await p.context().close();
  }));
});

test("banco: il fader cambia davvero il livello misurato, muto e solo zittiscono", PIANI, async () => {
  const p = await pagina(b); await banco(p); await suona(p);
  const id = await id1(p), prima = await livello(p, 0), db0 = await leggi(p, ["tracce", id, "gain_db"]);
  const f = p.locator(".fader").first(), r = await f.boundingBox();
  await p.mouse.move(r.x + r.width / 2, r.y + r.height / 2); await p.mouse.down(); await p.mouse.move(r.x + r.width / 2, r.y + r.height / 2 + 30, { steps: 6 }); await p.mouse.up();
  await p.waitForTimeout(700);
  const db1 = await leggi(p, ["tracce", id, "gain_db"]), dopo = await livello(p, 0);
  assert.ok(db1 < db0 - 3, `fader da ${db0} a ${db1}`); assert.ok(Math.abs(dopo - prima - (db1 - db0)) < 0.6, `misurato ${dopo - prima}, comandato ${db1 - db0}`);
  await p.keyboard.press("m"); await p.waitForTimeout(700); assert.ok(await livello(p, 0) < -90, "muto");
  await p.keyboard.press("m"); await p.keyboard.press("2"); await p.keyboard.press("s"); await p.waitForTimeout(700);
  assert.ok(await livello(p, 0) < -90, "il solo della seconda zittisce la prima"); assert.ok(await livello(p, 1) > -60, "la seconda si sente");
  puliti(p); await p.context().close();
});

test("banco: processori, riverbero, eco, ritardo e automazione cambiano il suono senza errori", PIANI, async () => {
  const p = await pagina(b); await banco(p); await suona(p);
  const id = await id1(p), n = 4, metti = async (via, v) => { await p.evaluate(([via, v]) => window.__stato.imposta(via, v, "prova"), [via, v]); await p.waitForTimeout(600); };
  const base = await livello(p, 0);
  await metti(["tracce", id, "compressore"], { attivo: true, soglia_db: -50, rapporto: 20, attacco_ms: 1, rilascio_ms: 200, ginocchio_db: 0, trucco_db: 0, mix: 1 });
  const compressa = await livello(p, 0); assert.ok(compressa < base - 12, `compressore: ${base} -> ${compressa}`);
  assert.ok(Number((await p.locator(".modulo-fx.largo .gr-testo").textContent()).replace(",", ".")) > 12, "riduzione visibile");
  await metti(["tracce", id, "compressore", "attivo"], false);
  assert.ok(Math.abs(await livello(p, 0) - base) < 0.6, "spento torna uguale");
  await metti(["tracce", id, "eq"], [{ attivo: true, tipo: "campana", freq: 440, gain_db: -18, q: 0.5 }]);
  assert.ok(await livello(p, 0) < base - 8, "eq"); await metti(["tracce", id, "eq"], []);
  await metti(["tracce", id, "automazione"], [{ t: 0, db: -20 }]);
  assert.ok(Math.abs(await livello(p, 0) - base + 20) < 0.8, "automazione"); await metti(["tracce", id, "automazione"], []);
  // mandate: con la traccia in uscita su un bus muto, al master resta solo l'effetto
  const altri = await p.evaluate(() => [...document.querySelectorAll(".canale")].slice(1, 4).map((x) => x.dataset.chi));
  for (const x of altri) await p.evaluate((x) => window.__stato.imposta(["tracce", x, "mute"], true, "x"), x);
  await metti(["bus", "voci", "gain_db"], -60); const M = n + 3;
  assert.ok(await livello(p, M) < -90, "bus chiuso");
  await metti(["tracce", id, "mandate", "riverbero_db"], 0); assert.ok(await livello(p, M) > -60, "riverbero"); await metti(["riverbero", "attivo"], false); await p.waitForTimeout(400); assert.ok(await livello(p, M) < -80, "riverbero spento");
  await metti(["tracce", id, "mandate", "eco_db"], 0); assert.ok(await livello(p, M) > -50, "eco"); await metti(["eco", "attivo"], false); assert.ok(await livello(p, M) < -80, "eco spento non lascia passare la mandata");
  for (const [via, v] of [[["tracce", id, "ritardo_ms"], -12.5], [["tracce", id, "larghezza"], 0.4], [["tracce", id, "gate", "attivo"], true], [["tracce", id, "deesser", "attivo"], true], [["tracce", id, "saturazione", "attivo"], true], [["master", "mono_sotto_hz"], 120], [["master", "saturazione", "attivo"], true], [["tracce", id, "hpf", "pendenza"], 24]]) await metti(via, v);
  puliti(p); await p.context().close();
});

test("banco: equalizzatore trascinabile, tastiera, annulla e ripeti, salva, avviso prima di uscire", PIANI, async () => {
  const p = await pagina(b); await banco(p);
  const id = await id1(p), eq = ["tracce", id, "eq"], q = await p.locator(".quadrante.eq").boundingBox();
  await p.mouse.dblclick(q.x + q.width * 0.5, q.y + q.height * 0.35);
  assert.equal((await leggi(p, eq)).length, 1);
  const [prima] = await leggi(p, eq), m = await p.locator('.punto[data-banda="0"]').boundingBox(), x = m.x + 12, y = m.y + 12;
  await p.mouse.move(x, y); await p.mouse.down(); await p.mouse.move(x + q.width * 0.13, y + 50, { steps: 10 }); await p.mouse.up();
  const [dopo] = await leggi(p, eq);
  assert.ok(dopo.freq > prima.freq * 1.8 && dopo.gain_db < prima.gain_db - 6, JSON.stringify([prima, dopo]));
  await p.keyboard.press("Control+z"); assert.deepEqual((await leggi(p, eq))[0], prima, "un trascinamento = un passo");
  await p.keyboard.press("Control+Shift+z"); assert.deepEqual((await leggi(p, eq))[0], dopo);
  await p.locator('.punto[data-banda="0"]').focus(); await p.keyboard.press("ArrowUp"); assert.ok((await leggi(p, eq))[0].gain_db > dopo.gain_db);
  // valore scritto a mano, fuori limite, doppio clic
  const fader = p.locator(".fader").first(), v = p.locator(".canale").first().locator("input.valore").last();
  await v.click(); await v.fill("-7,5"); await v.press("Enter"); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -7.5);
  await v.click(); await v.fill("99"); await v.press("Enter"); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -7.5); await p.waitForSelector(".avviso.errore");
  await fader.dblclick(); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), 0);
  await fader.focus(); await p.keyboard.press("ArrowDown"); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -0.5);
  // uscire con cambi non salvati
  assert.equal(await p.locator(".sporco").textContent(), "Non salvata");
  await p.evaluate(() => { location.hash = "#/lavori"; }); await p.click('dialog >> text="Resta qui"');
  await finche(() => p.evaluate(() => location.hash.startsWith("#/banco/")), 3000, "ritorno al banco"); assert.equal(await leggi(p, ["tracce", id, "gain_db"]), -0.5);
  await p.keyboard.press("Control+s"); await p.fill("dialog input", "Mix di prova"); await p.keyboard.press("Enter");
  await p.waitForFunction(() => document.querySelector(".sporco").textContent === "");
  const salvata = (await api(`/brani/${brano}/versioni`)).find((z) => z.nome === "Mix di prova"), intera = await api(`/versioni/${salvata.id}`);
  assert.equal(intera.parametri.tracce[id].gain_db, -0.5); assert.equal(intera.parametri.tracce[id].eq.length, 1);
  await p.keyboard.press("Control+z"); assert.equal(await p.locator(".sporco").textContent(), "Non salvata"); await p.keyboard.press("Control+y"); assert.equal(await p.locator(".sporco").textContent(), "");
  await p.reload(); await p.waitForSelector(".canale"); assert.equal(await p.locator('select[aria-label="Versione"] option:checked').textContent(), "Mix di prova");
  puliti(p); await p.context().close();
});

test("banco: automazione disegnata, tratto, copia e incolla, a parole", PIANI, async () => {
  const p = await pagina(b); await banco(p);
  const ids = await p.evaluate(() => [...document.querySelectorAll(".canale")].slice(0, 4).map((x) => Number(x.dataset.chi))), auto = ["tracce", ids[0], "automazione"], o = await p.locator(".banco-onda canvas").boundingBox();
  await p.keyboard.press("d");
  await p.mouse.move(o.x + 300, o.y + 40); await p.mouse.down(); for (let i = 1; i <= 40; i++) await p.mouse.move(o.x + 300 + i * 10, o.y + 40 + 25 * Math.sin(i / 6)); await p.mouse.up();
  const punti = await leggi(p, auto); assert.ok(punti.length >= 4 && punti.length < 40, `${punti.length} punti`); assert.ok(punti.every((x, i) => !i || x.t > punti[i - 1].t), "in ordine");
  await p.keyboard.press("Control+z"); assert.equal((await leggi(p, auto)).length, 0, "un disegno = un passo"); await p.keyboard.press("Control+y");
  await p.keyboard.press("d");
  await p.mouse.move(o.x + 100, o.y + 50); await p.mouse.down(); await p.mouse.move(o.x + 400, o.y + 50, { steps: 5 }); await p.mouse.up();
  assert.ok(await p.evaluate(() => window.__audio.durata) > 10, "tratto scelto"); assert.ok(await p.evaluate(() => window.__audio.da) < 6);
  await p.evaluate((i) => window.__stato.imposta(["tracce", i, "compressore", "attivo"], true, "x"), ids[0]);
  await p.click("h1"); await p.keyboard.press("c"); await p.keyboard.press("2"); await p.keyboard.press("v"); assert.equal(await leggi(p, ["tracce", ids[1], "compressore", "attivo"]), true);
  const g = await leggi(p, ["tracce", ids[0], "gain_db"]);
  await p.click('text="A parole"'); await p.fill('.dettaglio input[type=text]', "voce più avanti"); await p.keyboard.press("Enter");
  assert.equal(await leggi(p, ["tracce", ids[0], "gain_db"]), g + 1);
  for (const [t, via, f] of [["meno bassi", ["master", "eq"], (e) => e.some((z) => z.freq === 100 && z.gain_db === -1)], ["più caldo", ["master", "eq"], (e) => e.some((z) => z.freq === 250 && z.gain_db > 0)], ["più spazio", ["tracce", ids[0], "mandate", "riverbero_db"], (z) => z > -60], ["voce più indietro", ["tracce", ids[0], "gain_db"], (z) => z === g]]) {
    await p.fill('.dettaglio input[type=text]', t); await p.keyboard.press("Enter"); assert.ok(f(await leggi(p, via)), t);
  }
  puliti(p); await p.context().close();
});

test("banco: separazione con «parti comunque», poi le parti al posto della madre", PIANI, async () => {
  const p = await pagina(b); await banco(p, stereo);
  const madre = await id1(p);
  await p.click('text="Lavorazioni"'); await p.click('text="Separa le parti"'); await p.click('dialog button[type=submit]');
  const l = await finche(async () => (await api("/lavori?aperti=1")).find((x) => x.stato === "in_attesa"), 10000, "in attesa");
  const q = await pagina(b); await q.vai("lavori"); await q.click('text="Parti comunque"');
  await p.waitForSelector('dialog >> text=/Usale al posto/', { timeout: 20000 }); await p.click('dialog button[type=submit]');
  await p.waitForFunction((m) => !document.querySelector("dialog") && window.__stato.leggi(["tracce", m, "mute"]), madre, { timeout: 5000 });
  assert.equal(await p.locator(".canale").count(), 5 + 6); assert.equal(await leggi(p, ["tracce", madre, "mute"]), true);
  assert.equal(await p.locator(".canale.zitto").count(), 1); assert.ok(l.id);
  await suona(p); assert.ok(await livello(p, 1) > -60, "una parte suona"); puliti(p); puliti(q); await p.context().close(); await q.context().close();
});

test("confronto: volume pari davvero, passaggio, alla cieca, motivi, preferita", PIANI, async () => {
  const p = await pagina(b); await p.vai(`confronto/${brano}`);
  await p.waitForFunction(() => !document.querySelector(".suona").disabled, null, { timeout: 20000 });
  // le rese finte hanno volumi diversi (0,9 / 0,35 / 0,6): si rimisura quello che esce, coi guadagni applicati
  const r = await p.evaluate(async (id) => {
    const { trattoWav, Confronto } = await import("/statici/js/audio/confronto.js"), { lufs } = await import("/statici/js/audio/dinamica.js"), v = (await (await fetch(`/api/brani/${id}/versioni`)).json()).filter((x) => x.rese.some((y) => y.ascolto)).slice(0, 4);
    const c = new Confronto(), fuori = [];
    await c.prepara(v.map((x) => ({ chiave: String(x.id), carica: async (ctx, da, a) => { const w = await trattoWav(`/rese/${x.rese.find((y) => y.ascolto).id}/audio`, da, a), z = ctx.createBuffer(2, w.canali[0].length, w.fs); w.canali.forEach((d, i) => z.copyToChannel(d, i)); return z; } })), 5, 20);
    for (const x of c.voci) { const k = 10 ** (x.correzione / 20); fuori.push([x.lufs, lufs([0, 1].map((i) => x.buffer.getChannelData(i).map((s) => s * k))), x.piccoDb + x.correzione]); }
    c.chiudi(); return fuori;
  }, brano);
  assert.ok(Math.max(...r.map((x) => x[0])) - Math.min(...r.map((x) => x[0])) > 5, "in partenza sono diverse"); assert.ok(Math.max(...r.map((x) => x[1])) - Math.min(...r.map((x) => x[1])) < 0.05, JSON.stringify(r)); assert.ok(r.every((x) => x[2] <= 0), "nessuna satura");
  await p.click(".suona"); await p.keyboard.press("b"); assert.equal(await p.locator('.chiama[aria-pressed="true"]').textContent(), "B");
  await p.click('text="Ascolta alla cieca"'); assert.equal(await p.locator('.voce-ab:has-text("Naturale")').count(), 0); await p.locator('text="Scelgo questa"').first().click();
  await p.locator('text="Perché suona così"').first().click(); await p.waitForSelector('.motivi >> text=/rimbombo/');
  await p.locator('.voce-ab:has-text("Calda") >> text="Preferisci"').click(); await p.waitForSelector('.voce-ab:has-text("Calda") .segno.ok');
  assert.ok((await api(`/brani/${brano}/versioni`)).find((x) => x.nome === "Calda").preferita);
  puliti(p); await p.context().close();
});

test("confronto: la differenza è mix meno originale, al suo livello vero, e resta fuori dalla cieca; Originale e Mix si scambiano suonando", PIANI, async () => {
  // «Bis dal vivo» nasce da una registrazione sola: ha un originale intero
  if (!(await api(`/brani/${stereo}/versioni`)).some((x) => x.origine === "auto")) { await api("/lavori", "POST", { tipo: "automix", brano_id: stereo, stili: ["naturale", "calda"], riferimento_id: null, usa_gusto: false }); await lavoriFiniti(); }
  for (const v of (await api(`/brani/${stereo}/versioni`)).filter((x) => !x.rese.length)) await api("/lavori", "POST", { tipo: "rendi", versione_id: v.id });
  await lavoriFiniti();
  const p = await pagina(b); await p.addInitScript(() => { const s = AudioBufferSourceNode.prototype.start; window.__partenze = 0; AudioBufferSourceNode.prototype.start = function (...a) { window.__partenze++; return s.apply(this, a); }; }); await p.vai(`confronto/${stereo}`);
  await p.waitForFunction(() => !document.querySelector(".suona").disabled, null, { timeout: 20000 });
  const r = await p.evaluate(async () => {
    const { Confronto } = await import("/statici/js/audio/confronto.js"), c = new Confronto(), FS = 48000;
    // base: seno a 440; mix: la stessa base al doppio del volume, più un seno a 3000 solo a destra
    const voce = (chiave, k, extra) => ({ chiave, carica: async (ctx, da, a) => { const n = Math.round((a - da) * FS), z = ctx.createBuffer(2, n, FS); for (let q = 0; q < 2; q++) { const x = z.getChannelData(q); for (let i = 0; i < n; i++) { const t = da + i / FS; x[i] = k * 0.1 * Math.sin(2 * Math.PI * 440 * t) + q * extra * Math.sin(2 * Math.PI * 3000 * t); } } return z; } });
    const base = voce("originale", 1, 0), uguale = voce("uguale", 2, 0), diverso = voce("diverso", 2, 0.05), d = (k) => ({ chiave: `d-${k}`, meno: [k, "originale"] });
    await c.prepara([base, uguale, diverso, d("uguale")], 5, 9);
    const nulla = c.voci[3].piccoDb; c.scegli("d-uguale"); c.avvia(); await new Promise((f) => setTimeout(f, 100));      // suonando, le giunte del ciclo vengono cucite
    await c.prepara([base, uguale, diverso, d("diverso")], 5, 9);
    const v = c.voci, x = v[3], g = 10 ** ((v[0].lufs - v[2].lufs) / 20); c.ferma(); v.forEach((y) => { y.scuci?.(); y.scuci = y.giro = null; });
    let errore = 0; for (let q = 0; q < 2; q++) { const m = v[2].buffer.getChannelData(q), o = v[0].buffer.getChannelData(q), s = x.buffer.getChannelData(q); for (let i = 0; i < s.length; i++) errore = Math.max(errore, Math.abs(s[i] - (m[i] * g - o[i]))); }
    const fuori = { nulla, errore, picco: x.piccoDb, attuale: c.attuale, pari: x.correzione - v[0].correzione, testa: x.testa[0].length, satura: Math.max(...v.map((y) => y.piccoDb + y.correzione)) };
    await c.prepara([d("manca"), base], 5, 9); fuori.manca = c.voci[0].errore; c.chiudi(); return fuori;
  });
  const t = JSON.stringify(r); console.log("differenza", t);
  assert.ok(r.nulla < -90, `stesso suono a volume diverso: niente differenza ${t}`); assert.ok(r.errore < 1e-6, t); assert.ok(r.picco > -40, t); assert.equal(r.attuale, "d-diverso"); assert.ok(Math.abs(r.pari) < 1e-9, t); assert.equal(r.testa, 480); assert.ok(r.satura <= 0, t); assert.match(r.manca, /Manca/);
  // i due bottoni: tutte le voci partono una volta sola, poi si cambia soltanto quale si sente
  const orig = p.locator(".diretto button").nth(0), mix = p.locator(".diretto button").nth(1), premuto = (x) => x.getAttribute("aria-pressed");
  const secondi = async () => { const [m, s] = (await p.textContent(".tempo-ora")).replace(",", ".").split(":").map(Number); return m * 60 + s; };
  assert.equal(await premuto(mix), "true", "si parte dal mix"); await p.click(".suona"); await p.waitForTimeout(600);
  const partite = await p.evaluate(() => window.__partenze), t1 = await secondi(); assert.ok(partite > 2);
  for (const [b1, b2] of [[orig, mix], [mix, orig], [orig, mix]]) { await b1.click(); assert.equal(await premuto(b1), "true"); assert.equal(await premuto(b2), "false"); assert.match(await p.textContent(".suona"), /Ferma/); }
  await p.keyboard.press("m"); assert.equal(await premuto(mix), "true"); await p.keyboard.press("o"); assert.equal(await premuto(orig), "true");
  assert.equal(await p.evaluate(() => window.__partenze), partite, "cambiando niente riparte"); assert.ok(await secondi() > t1, "il tempo va avanti");
  await p.keyboard.press("a"); assert.match(await mix.textContent(), /\(A\)/); assert.equal(await premuto(mix), "true"); await p.click(".suona");
  const riga = p.locator('.voce-ab[data-chiave^="differenza-"]'); assert.equal(await riga.count(), 1); assert.match(await riga.textContent(), /non c'è differenza/);      // qui originale e mix finti sono lo stesso suono a volumi diversi
  const menu = riga.locator("select"), altra = await menu.locator("option").evaluateAll((l) => l.find((x) => !x.selected).value);
  await riga.locator(".chiama").click(); await menu.selectOption(altra); await p.waitForFunction(() => !document.querySelector(".suona").disabled);
  assert.equal(await menu.inputValue(), altra); assert.equal(await riga.locator(".chiama").getAttribute("aria-pressed"), "true", "cambiando mix si resta sulla differenza");
  const tutte = await p.locator(".voce-ab").count(); await p.click('text="Ascolta alla cieca"'); assert.equal(await p.locator(".voce-ab").count(), tutte - 1); assert.equal(await p.locator(".voce-ab select").count(), 0); assert.equal(await p.locator(".diretto").isVisible(), false);
  puliti(p); await p.context().close();
});

test("il ciclo si chiude senza schiocco, nel banco e nel confronto", PIANI, async () => {
  const p = await pagina(b); await banco(p); const id = await id1(p), chiesti = [];
  p.on("request", (r) => { const m = r.url().match(/tracce\/(\d+)\/audio\?da=([\d.]+)/); if (m && Number(m[1]) === id) chiesti.push(Number(m[2])); });
  await suona(p);
  // seno a 440 Hz e armoniche: con questa fine il taglio nudo cade lontano dallo zero
  const prova = (da, a) => p.evaluate(async ([id, da, a]) => {
    const au = window.__audio, x0 = (b) => b.getChannelData(0), salto = (x, n = x.length) => Math.abs(x[n - 1] - x[0]), passo = (x) => x.reduce((m, v, i) => (i ? Math.max(m, Math.abs(v - x[i - 1])) : 0), 0);
    au.tratto(da, a);
    for (let i = 0; i < 200 && !au.buffer.get(id); i++) await new Promise((f) => setTimeout(f, 50));
    const nudo = x0(await au.ctx.decodeAudioData(await (await fetch(`/api/tracce/${id}/audio?da=${da}&a=${a}`)).arrayBuffer())), cucito = x0(au.buffer.get(id));
    let diversi = 0; for (let i = 0; i < nudo.length; i++) if (nudo[i] !== cucito[i]) diversi++;
    return { nudo: salto(nudo), cucito: salto(cucito), passo: passo(nudo), diversi, lunghi: [nudo.length, cucito.length], dentro: [passo(cucito)] };
  }, [id, da, a]);
  for (const [da, a, tetto] of [[5, 15 + 0.2 / 440, 480], [0, 10 + 0.2 / 440, 288]]) {
    const r = await prova(da, a), testo = JSON.stringify(r); p.salti = [...(p.salti ?? []), testo];
    assert.ok(r.nudo > r.passo * 1.5, `prova che non prova: ${testo}`); assert.ok(r.cucito <= r.passo, testo);
    assert.equal(r.lunghi[0], r.lunghi[1]); assert.ok(r.diversi <= tetto, testo); assert.ok(r.dentro[0] <= r.passo * 1.5, testo);
  }
  console.log("salti banco", p.salti.join(" "));
  // 120 s sono il massimo del server: lì niente testa, o la richiesta verrebbe rifiutata
  await p.evaluate(() => { window.__audio.tratto(5, 125); }); await p.waitForFunction(() => window.__audio.suona);
  assert.deepEqual(chiesti.map((x) => Math.round(x * 100) / 100).slice(-1), [5]); assert.ok(chiesti.some((x) => Math.abs(x - 4.99) < 1e-6));
  const c = await p.evaluate(async (id) => {
    const { Confronto } = await import("/statici/js/audio/confronto.js"), c = new Confronto(), salto = (v) => { const x = v.buffer.getChannelData(0), n = Math.round(c.ciclo * 48000); return Math.abs(x[n - 1] - x[0]); };
    const voce = (chiave, taglio) => ({ chiave, carica: async (ctx, da, a) => ctx.decodeAudioData(await (await fetch(`/api/tracce/${id}/audio?da=${da}&a=${a - taglio}`)).arrayBuffer()) });
    const lunga = voce("lunga", 0), a = 15 + 0.2 / 440;
    await c.prepara([lunga], 5, a); c.avvia(); const intera = c.voci[0].buffer.getChannelData(0).slice(), uno = salto(c.voci[0]);
    // arriva una voce più corta: il ciclo si accorcia e la giunta della prima si rifà più indietro
    await c.prepara([lunga, voce("corta", 1)], 5, a); if (!c.suona) c.avvia();
    const due = c.voci.map(salto), n = Math.round(c.ciclo * 48000), x = c.voci[0].buffer.getChannelData(0); let oltre = 0; for (let i = n; i < x.length - 480; i++) if (x[i] !== intera[i]) oltre++;
    const fuori = { uno, due, oltre, ciclo: c.ciclo }; c.chiudi(); return fuori;
  }, id);
  console.log("salti confronto", JSON.stringify(c));
  assert.ok([c.uno, ...c.due].every((x) => x < 0.05), JSON.stringify(c)); assert.equal(c.oltre, 0); assert.ok(Math.abs(c.ciclo - 9 - 0.2 / 440) < 1e-4);
  puliti(p); await p.context().close();
});

test("banco: i cambi non salvati si riprendono dopo una caduta del browser", PIANI, async () => {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 }, locale: "it-IT" }), nuova = async () => { const p = await c.newPage(); p.errori = []; p.on("pageerror", (e) => p.errori.push(e.message)); p.vai = async (via) => { await p.goto(`${STUDIO}/#/${via}`); await p.waitForSelector("main > *:not(.vuoto)"); }; return p; };
  const v = (await api(`/brani/${stereo}/versioni`))[0].id, chiavi = (p) => p.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("bozza."))), dialogo = 'dialog >> text="Riprendi"';
  let p = await nuova(); await banco(p, `${stereo}/${v}`); const id = await id1(p), via = ["tracce", id, "gain_db"], prima = await leggi(p, via);
  // quattro bozze vecchie più una guasta: alla sesta se ne va la più vecchia
  await p.evaluate(() => { for (let i = 1; i <= 5; i++) localStorage.setItem(`bozza.90000${i}`, i === 3 ? "{guasta" : JSON.stringify({ quando: i, radice: {} })); });
  await p.evaluate((x) => window.__stato.imposta(x, -9.5, "prova"), via);
  await p.waitForFunction((k) => localStorage.getItem(k), `bozza.${v}`, { timeout: 5000 });
  assert.deepEqual((await chiavi(p)).sort(), [`bozza.${v}`, "bozza.900001", "bozza.900002", "bozza.900004", "bozza.900005"].sort());
  await p.close();                                               // senza beforeunload: come una caduta
  p = await nuova(); await banco(p, `${stereo}/${v}`); await p.click(dialogo); await p.waitForFunction(() => !document.querySelector("dialog[open]") && window.__stato.sporco);
  assert.equal(await leggi(p, via), -9.5); assert.equal(await p.locator(".sporco").textContent(), "Non salvata");
  await p.keyboard.press("Control+z"); assert.equal(await leggi(p, via), prima, "la ripresa si annulla"); await p.keyboard.press("Control+y"); await p.close();
  // anche dal collegamento senza versione si arriva alla bozza
  p = await nuova(); p.goto(`${STUDIO}/#/banco/${stereo}`); await p.waitForSelector(dialogo); assert.ok(p.url().endsWith(`/${v}`), p.url()); await p.keyboard.press("Escape"); await p.close();
  p = await nuova(); await banco(p, `${stereo}/${v}`); await p.click('dialog >> text="Butta"'); await p.waitForFunction((k) => !localStorage.getItem(k), `bozza.${v}`);
  assert.equal(await leggi(p, via), prima);
  // uscire buttando i cambi, o salvarli, toglie anche la bozza
  for (const come of ["Butta i cambi", "Salva ed esci"]) {
    await p.evaluate((x) => window.__stato.imposta(x, -8, "prova"), via); await p.waitForFunction((k) => localStorage.getItem(k), `bozza.${v}`, { timeout: 5000 });
    await p.evaluate(() => { location.hash = "#/lavori"; }); await p.click(`dialog >> text="${come}"`);
    if (come === "Salva ed esci") { await p.fill("dialog input", "Dalla bozza"); await p.keyboard.press("Enter"); }
    await p.waitForSelector('h1:text-is("Lavori")'); await p.waitForTimeout(2300); assert.ok(!(await chiavi(p)).includes(`bozza.${v}`), come);
    if (come === "Butta i cambi") { await p.vai(`banco/${stereo}/${v}`); await p.waitForSelector(".canale"); await p.waitForTimeout(300); assert.equal(await p.locator("dialog[open]").count(), 0); }
  }
  assert.deepEqual(p.errori, []); await c.close();
});

test("progetto: caricamento a pezzi con ripresa, dal disco, cestino e ritorno; taglia: proposte e brano", PIANI, async () => {
  const p = await pagina(b), nome = "Nuovo gruppo";
  await p.vai(""); await p.click('text="Nuovo progetto"'); await p.fill("dialog input", nome); await p.keyboard.press("Enter"); await p.waitForSelector(".deposito");
  const pid = Number((await p.evaluate(() => location.hash)).match(/\d+/)[0]);
  // 40 MB = due pezzi; dal terzo invio in poi la rete cade una volta: deve riprendere da solo
  let giri = 0; await p.route("**/carica?**", (r) => (++giri === 3 ? r.abort() : r.continue()));
  await p.setInputFiles("input[type=file]", { name: "prova sala.wav", mimeType: "audio/wav", buffer: Buffer.alloc(40 * 1024 * 1024, 1) });
  const s = await finche(async () => (await api(`/progetti/${pid}/sorgenti`)).find((x) => x.stato === "pronta"), 40000, "sorgente pronta");
  assert.equal(s.byte, 40 * 1024 * 1024); assert.ok(giri >= 4, "c'è stata la ripresa");
  p.errori = p.errori.filter((x) => !x.includes("ERR_FAILED"));
  await p.click('text="Sfoglia il disco"'); await p.click('dialog >> text="Live 2019"'); await p.click('dialog >> text="Bis.wav"'); await p.click("dialog button[type=submit]");
  await p.waitForSelector('.elenco >> text="Bis.wav"'); await finche(async () => (await api(`/progetti/${pid}/sorgenti`)).filter((x) => x.stato === "pronta").length === 2, 20000, "copiata dal disco");
  await p.click('[aria-label="Altro per Bis.wav"]'); await p.click('[role=menuitem] >> text="Sposta nel cestino"'); await p.click("dialog button[type=submit]");
  await p.click('text="Rimetti a posto"'); await p.waitForSelector('.elenco >> text="Bis.wav"');
  await p.vai("taglia/1"); await p.locator('text="Vedi"').nth(1).click(); assert.equal(await p.inputValue("input.tempo"), "3:22,0");
  await p.click('text="Crea un brano dal tratto"'); await p.fill('dialog input[type=text]', "Secondo pezzo"); await p.keyboard.press("Enter");
  const br = await finche(async () => (await api("/progetti/1/brani")).find((x) => x.nome === "Secondo pezzo" && x.stato === "pronto"), 30000, "brano creato"); assert.equal(Math.round(br.durata_s), 168);
  puliti(p); await p.context().close();
});

test("banco: mono e -20 dB toccano solo l'ascolto, correlazione e volume intero sono misurati", PIANI, async () => {
  const p = await pagina(b); await banco(p); await suona(p);
  /** Quanto sinistra e destra differiscono, e quanto è forte, proprio prima delle casse (dB). */
  const casse = () => p.evaluate(async () => {
    // la differenza si fa dentro il grafo: leggere i due lati uno dopo l'altro li prende sfasati di un blocco
    const a = window.__audio, c = a.ctx, due = new GainNode(c, { channelCount: 2, channelCountMode: "explicit" }), s = c.createChannelSplitter(2), meno = new GainNode(c, { gain: -1 });
    const [scarto, forte] = [0, 1].map(() => new AnalyserNode(c, { fftSize: 32768 }));
    due.connect(s); s.connect(forte, 0); s.connect(scarto, 0); s.connect(meno, 1); meno.connect(scarto); a.ascolto.connect(due);
    const q = [0, 0];                                 // tre finestre di fila: il suono finto va e viene ogni due secondi
    for (let k = 0; k < 3; k++) { await new Promise((f) => setTimeout(f, 683)); [scarto, forte].forEach((x, i) => { const v = new Float32Array(32768); x.getFloatTimeDomainData(v); for (const y of v) q[i] += y * y; }); }
    a.ascolto.disconnect(due);
    const [d, f] = q.map((x) => 10 * Math.log10(x / 98304 + 1e-14));
    return { scarto: d, forte: f };
  });
  const canale = () => p.evaluate(() => { const v = window.__audio.livelli; return v[v.length - 2]; }), foto = () => p.evaluate(() => JSON.stringify(window.__stato.radice)), prima = await foto();
  const a = await casse(); assert.ok(a.scarto > -60, `stereo: ${a.scarto}`);
  await p.click('.sala >> text="Mono"'); await p.waitForTimeout(300); const m = await casse(); assert.ok(m.scarto < -110, `mono: ${m.scarto}`); assert.ok(m.forte > -60, "in mono si sente");
  await p.click('.sala >> text="Mono"'); await p.click(".sala .tasto:last-child"); await p.waitForTimeout(300); const d = await casse();
  assert.ok(Math.abs(d.forte - a.forte + 20) < 1.5, `attenuato: ${d.forte} contro ${a.forte}`); assert.ok(d.scarto > -90, "tornato stereo");
  const c = await canale(); assert.ok(c > 0 && c <= 1.0001, `correlazione ${c}`); assert.equal(await foto(), prima, "il mix non cambia");
  // una traccia coi due lati uguali sta a +1
  await p.evaluate(() => { const t = [...document.querySelectorAll(".canale")].find((x) => x.getAttribute("aria-label") === "Basso"); t.querySelector(".solo-t").click(); }); await p.waitForTimeout(800);
  assert.ok(await canale() > 0.999, `basso: ${await canale()}`);
  const i = await p.evaluate(() => [window.__audio.volumeIntero(), window.__audio.volumeBreve()]); assert.ok(i[0] > -60 && i[0] < 0 && i[1] < 0, String(i));
  puliti(p); await p.context().close();
});

test("banco su telefono, in piedi e di traverso: una parte per volta, tutto dentro lo schermo", PIANI, async () => {
  for (const viewport of [{ width: 390, height: 844 }, { width: 844, height: 390 }]) {
    const p = await pagina(b, { viewport, hasTouch: true, isMobile: true }); await banco(p);
    const dentro = () => p.evaluate(() => [...document.querySelectorAll(".banco > *, .canale.scelto > *, .schede > *")].filter((e) => { const r = e.getBoundingClientRect(); return e.checkVisibility() && r.width && (r.right > innerWidth + 1 || r.bottom > innerHeight + 1 || r.left < -1); }).map((e) => e.className));
    assert.equal(await p.locator(".canali").isVisible(), true); assert.equal(await p.locator(".dettaglio").isVisible(), false); assert.deepEqual(await dentro(), []);
    await p.locator(".canale .nome-canale").nth(1).tap(); await p.locator(".quadrante.eq").waitFor(); assert.equal(await p.locator(".canale:visible").count(), 1); assert.deepEqual(await dentro(), []);
    for (const [s, t] of [["ingresso", "Gate"], ["dinamica", "Compressore"], ["mandate", "Mandate"]]) { await p.tap(`.scheda[data-scheda=${s}]`); await p.locator(`.dettaglio h3 >> text="${t}"`).waitFor(); assert.equal(await p.locator(".quadrante.eq").isVisible(), false); }
    const prima = await p.textContent(".dettaglio h2"); await p.tap('[aria-label="Canale dopo"]'); assert.notEqual(await p.textContent(".dettaglio h2"), prima);
    if (viewport.height > 600) { const r = await p.locator(".ponte").boundingBox(); await p.touchscreen.tap(r.x + r.width - 8, r.y + 20); await p.locator('.dettaglio h3 >> text="Limiter"').waitFor(); }
    await p.tap(".viste [data-vista=onda]"); await p.locator(".banco-onda canvas").waitFor(); assert.equal(await p.locator('text="Disegna il volume"').isVisible(), true); assert.deepEqual(await dentro(), []);
    puliti(p); await p.context().close();
  }
});

test("cambi rapidi di pagina e clic sul fondo della striscia", async () => {
  const p = await pagina(b); await p.vai("");
  // la pagina superata non deve coprire quella nuova col suo avviso d'attesa
  await p.evaluate(([x, y]) => { location.hash = `#/banco/${x}`; setTimeout(() => { location.hash = `#/confronto/${y}`; }, 0); }, [brano, brano]);
  await p.waitForTimeout(1500); assert.match(await p.textContent("h1"), /^Confronto/);
  await banco(p); await p.locator('.canale[data-chi="master"]').click({ position: { x: 20, y: 8 } });
  await p.waitForSelector('.dettaglio >> text="Limiter"'); puliti(p); await p.context().close();
});

test("la pagina non esce dalla politica di sicurezza", async () => {
  const r = await fetch(`${STUDIO}/`); const csp = r.headers.get("content-security-policy");
  assert.ok(csp.includes("script-src 'self'") && !csp.split(";").find((x) => x.trim().startsWith("script-src")).includes("unsafe"));
  const t = await r.text(); assert.ok(!/ on\w+=|<style|javascript:|https?:\/\//i.test(t));
});
