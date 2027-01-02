// Le formule dell'anteprima (browser) contro i vettori del motore. Lancio: node --test tests/e2e/vettori.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { Compressore, Gate, DeEsser, EqDinamico, Campo, Eco, impulsoRiverbero, automazioneDb, guadagno, lufs } from "../../pannello/statici/js/audio/dinamica.js";
import { Finale, Saturazione as Saturazione4, Attesa } from "../../pannello/statici/js/audio/finale.js";
import { VolumeFinale, curvaAbbina, lufsDa } from "../../pannello/statici/js/audio/volume.js";
import { Saturazione } from "./saturazione_semplice.mjs";

const cartella = new URL("../vettori/", import.meta.url);
const EFFETTI = { compressore: Compressore, gate: Gate, deesser: DeEsser, saturazione: Saturazione, larghezza: Campo, mono_sotto: Campo, eco: Eco };

function calcola(v) {
  if (v.effetto === "impulso_riverbero") return impulsoRiverbero(v.parametri);
  const x = v.ingresso.map((c) => Float32Array.from(c)), n = x[0].length;
  if (v.effetto === "volume") return x.map((c) => c.map((s, i) => s * guadagno(v.parametri.gain_db + automazioneDb(v.parametri.automazione, i / v.fs))));
  if (v.effetto === "pan") {                      // la legge di StereoPannerNode, che l'anteprima usa così com'è
    const p = v.parametri.pan, u = (x.length === 1 ? (p + 1) / 2 : p <= 0 ? p + 1 : p) * Math.PI / 2, [c, s] = [Math.cos(u), Math.sin(u)];
    if (x.length === 1) return [x[0].map((m) => m * c), x[0].map((m) => m * s)];
    const [L, R] = x;
    return p <= 0 ? [L.map((l, i) => l + R[i] * c), R.map((r) => r * s)] : [L.map((l) => l * c), R.map((r, i) => r + L[i] * s)];
  }
  const e = new EFFETTI[v.effetto](v.parametri);
  for (let i = 0; i < n; i += 128) { const pezzi = x.map((c) => c.subarray(i, Math.min(n, i + 128))); e.passa(pezzi, pezzi[0].length); }
  return x;
}

const file = readdirSync(cartella).filter((f) => f.endsWith(".json"));
test("i vettori ci sono", () => assert.ok(file.length >= 20));
for (const f of file) test(f, () => {
  const v = JSON.parse(readFileSync(new URL(f, cartella), "utf8")), y = calcola(v);
  assert.equal(y.length, v.atteso.length);
  let peggio = 0;
  v.atteso.forEach((c, k) => { assert.equal(y[k].length, c.length); c.forEach((a, i) => { peggio = Math.max(peggio, Math.abs(a - y[k][i])); }); });
  assert.ok(peggio < v.tolleranza, `scarto massimo ${peggio}`);
});
test("LUFS: seno 997 Hz stereo a -23 dBFS = -23 LUFS (EBU 3341)", () => {
  const x = Float32Array.from({ length: 48000 * 5 }, (_, i) => 10 ** (-23 / 20) * Math.sin(2 * Math.PI * 997 * i / 48000));
  assert.ok(Math.abs(lufs([x, x]) + 23) < 0.1, String(lufs([x, x])));
});
test("compressore che ascolta da 100 Hz: stessi numeri del motore, spento o mancante = come prima, si accende al volo", () => {
  const segnale = () => Float64Array.from({ length: 96000 }, (_, i) => { const t = (i % 24000) / 48000; return 0.7 * Math.sin(2 * Math.PI * 60 * t) * Math.exp(-t / 0.08) + 0.15 * Math.sin(2 * Math.PI * 1000 * i / 48000); });
  const p = { attivo: true, soglia_db: -20, rapporto: 2.5, attacco_ms: 15, rilascio_ms: 120, ginocchio_db: 9, trucco_db: 0, mix: 1 };
  const passa = (e, x, da = 0) => { for (let i = da; i < x.length; i += 128) { const b = x.subarray(i, i + 128); e.passa([b], b.length); } return x; };
  const y = passa(new Compressore({ ...p, ascolta_da_hz: 100 }), segnale()), prima = passa(new Compressore(p), segnale());
  for (const [k, v] of [[1000, 0.32615716787897703], [24500, -0.2746249486071698], [50123, -0.12605059094594556], [95999, -0.016221280211649904]]) assert.ok(Math.abs(y[k] - v) < 1e-9, `${k}: ${y[k]}`);
  assert.deepEqual(passa(new Compressore({ ...p, ascolta_da_hz: 0 }), segnale()), prima);
  const e = new Compressore(p), x = segnale();
  e.regola({ ...p, ascolta_da_hz: 100 }); assert.deepEqual(passa(e, x), y);
  e.regola(p); assert.equal(e.f, null);
});

// ---------------------------------------------------------------- quello che nasce dal motore vero (tests/vettori/genera_motore.py)
const motore = JSON.parse(readFileSync(new URL("motore/tutti.json", cartella), "utf8"));
const campioni = (t) => { const b = Buffer.from(t, "base64"); return new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); };
const ingresso = motore.ingresso.map(campioni);
for (const [nome, v] of Object.entries(motore.casi)) test(`come il motore: ${nome}`, () => {
  const e = { finale: Finale, saturazione: Saturazione4, eqdin: EqDinamico, comandato: Compressore }[v.effetto], f = new e(v.parametri), lat = f.lat ?? 0, n = ingresso[0].length;
  const comandato = v.effetto === "comandato", da = comandato ? [ingresso[1].map((x) => x * 0.5), ingresso[0].map((x) => x * 0.5)] : ingresso;
  const x = da.map((c) => { const y = new Float32Array(Math.ceil((n + lat) / 128) * 128); y.set(c); return y; }), chiave = new Float32Array(x[0].length);
  chiave.set(ingresso[0]);
  for (let i = 0; i < x[0].length; i += 128) f.passa(x.map((c) => c.subarray(i, i + 128)), 128, comandato ? [chiave.subarray(i, i + 128)] : undefined);
  let peggio = 0, dove = 0;
  v.atteso.map(campioni).forEach((a, c) => a.forEach((w, k) => { const d = Math.abs(w - x[c][k * motore.passo + lat]); if (d > peggio) { peggio = d; dove = k * motore.passo; } }));
  assert.ok(peggio < 2e-4, `scarto massimo ${peggio} al campione ${dove}`);
});
test("ritardo puro: esatto al campione", () => {
  const a = new Attesa({ campioni: 40 }), x = Float32Array.from({ length: 512 }, (_, i) => i + 1), y = x.slice();
  for (let i = 0; i < 512; i += 128) a.passa([y.subarray(i, i + 128)], 128);
  assert.ok(y.every((v, i) => v === (i < 40 ? 0 : i - 39)));
});
test("somiglianza al riferimento: stesso filtro del motore, e si scala con l'intensità", () => {
  const a = motore.abbina, atteso = campioni(a.atteso[0]), h = curvaAbbina(a, a.intensita);
  assert.equal(h.length, atteso.length);
  let peggio = 0; h.forEach((v, i) => { peggio = Math.max(peggio, Math.abs(v - atteso[i])); });
  assert.ok(peggio < 1e-4, `scarto massimo ${peggio}`);
  const nulla = curvaAbbina(a, 0); assert.ok(Math.abs(nulla[2048] - 1) < 1e-3 && Math.abs(nulla[2000]) < 1e-3, "a zero passa tutto uguale");
});
test("volume finale: arriva al voluto, rispetta la resa, tace nel silenzio", () => {
  const energia = (db) => 10 ** ((db + 0.691) / 10), corri = (v, db, voluto, giri = 600) => { for (let i = 0; i < giri; i++) { const e = energia(db), g = 10 ** (v.db / 20); v.senti({ prima: e, dopo: e * g * g, guadagno: g }, voluto); } return v.db; };
  assert.ok(Math.abs(lufsDa(Array(100).fill(energia(-20))) + 20) < 1e-9);
  const v = new VolumeFinale(); assert.ok(Math.abs(corri(v, -23, -14) - 9) < 0.05, String(v.db)); assert.equal(v.stimato, true);
  v.noto = 4.2; corri(v, -23, -14, 1); assert.equal(v.db, 4.2); assert.equal(v.stimato, false);
  const s = new VolumeFinale(); s.scarto = 3; assert.ok(Math.abs(corri(s, -23, -14) - 6) < 0.05, "un'introduzione piano resta piano");
  const z = new VolumeFinale(); assert.equal(corri(z, -200, -14), 0); corri(v, -23, null, 1); assert.equal(v.db, 0);
});
