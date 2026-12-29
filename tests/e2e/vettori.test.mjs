// Le formule dell'anteprima (browser) contro i vettori del motore. Lancio: node --test tests/e2e/vettori.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { Compressore, Gate, DeEsser, Saturazione, Campo, Eco, impulsoRiverbero, automazioneDb, guadagno, lufs } from "../../pannello/statici/js/audio/dinamica.js";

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
