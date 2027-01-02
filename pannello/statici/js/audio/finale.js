// Quello che nell'anteprima costa di più, uguale al motore: saturazione sovracampionata e limiter a picco vero.
// Come dinamica.js: niente browser, gira nell'AudioWorklet e in Node. `LAT` = campioni di ritardo in uscita.
import { Biquad, FiltroK, lin } from "./dinamica.js";

const FS = 48000, dB = (a) => 20 * Math.log10(a);
function bessel0(x) { let s = 1, t = 1; for (let k = 1; t > s * 1e-17; k++) { t *= (x / (2 * k)) ** 2; s += t; } return s; }
const sinc = (x) => (x === 0 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x));

// ---------------------------------------------------------------- saturazione a 4x
const PRESE = 161, META = 80;
export const LAT_SAT = 40;
// lo stesso filtro del motore: seno cardinale a 24 kHz con finestra di Kaiser (beta 9)
const FIR = Float64Array.from({ length: PRESE }, (_, k) => sinc((k - META) / 4) / 4 * bessel0(9 * Math.sqrt(1 - ((k - META) / META) ** 2)));
{ const s = FIR.reduce((a, x) => a + x, 0); for (let k = 0; k < PRESE; k++) FIR[k] /= s; }
const CENTRO = 4 * FIR[META];
// le tre posizioni fra due campioni; quella sul campione è un solo peso
const FASI4 = [1, 2, 3].map((p) => Float64Array.from({ length: 40 }, (_, k) => 4 * FIR[4 * (39 - k) + p]));

/** Sovracampiona solo la differenza fra curva e originale. Ritardo LAT_SAT. */
export class Saturazione {
  lat = LAT_SAT;
  constructor(p) { this.f = new Biquad("passa_alto", 10); this.regola(p); this.g = lin(p.drive_db); this.mix = p.mix; this.x = []; this.d = []; this.zitto = [1e9, 1e9]; }
  regola(p) { this.p = p; }
  passa(canali, n) {
    const { tipo, mix: mx } = this.p, gx = lin(this.p.drive_db), T = Math.tanh(0.2), N = 1 - T * T, [A, B, C] = FASI4;
    let g = this.g, mix = this.mix;
    for (let c = 0; c < canali.length; c++) {
      const x = canali[c];
      if (!this.x[c] || this.x[c].length !== 40 + n) { this.x[c] = new Float64Array(40 + n); this.d[c] = new Float64Array(PRESE - 1 + 4 * n); this.zitto[c] = 1e9; }
      const xx = this.x[c], dd = this.d[c];
      let vivo = false;
      for (let i = 0; i < n; i++) { const v = x[i]; xx[40 + i] = v; if (v !== 0) vivo = true; }
      this.zitto[c] = vivo ? 0 : this.zitto[c] + n;
      if (this.zitto[c] > 2400) { for (let i = 0; i < n; i++) x[i] = 0; if (c === 0) { g = gx; mix = mx; } continue; }      // tracce in pausa: niente conti
      g = this.g; mix = this.mix;
      for (let i = 0; i < n; i++) {
        if (g !== gx) { g += (gx - g) * 0.005; if (Math.abs(gx - g) < 1e-5) g = gx; }
        if (mix !== mx) { mix += (mx - mix) * 0.005; if (Math.abs(mx - mix) < 1e-5) mix = mx; }
        let b = 0, h = 0, e = 0;
        for (let k = 0; k < 40; k++) { const v = xx[i + 1 + k]; b += A[k] * v; h += B[k] * v; e += C[k] * v; }
        const o = PRESE - 1 + 4 * i, a = CENTRO * xx[i + 20];
        if (tipo === "nastro") { dd[o] = Math.tanh(g * a) / g - a; dd[o + 1] = Math.tanh(g * b) / g - b; dd[o + 2] = Math.tanh(g * h) / g - h; dd[o + 3] = Math.tanh(g * e) / g - e; }
        else if (tipo === "morbida") { dd[o] = a / (1 + Math.abs(g * a)) - a; dd[o + 1] = b / (1 + Math.abs(g * b)) - b; dd[o + 2] = h / (1 + Math.abs(g * h)) - h; dd[o + 3] = e / (1 + Math.abs(g * e)) - e; }
        else { dd[o] = (Math.tanh(g * a + 0.2) - T) / (g * N) - a; dd[o + 1] = (Math.tanh(g * b + 0.2) - T) / (g * N) - b; dd[o + 2] = (Math.tanh(g * h + 0.2) - T) / (g * N) - h; dd[o + 3] = (Math.tanh(g * e + 0.2) - T) / (g * N) - e; }
        const q = 4 * i;
        let s = FIR[META] * dd[q + META];
        for (let k = 0; k < META; k++) s += FIR[k] * (dd[q + k] + dd[q + PRESE - 1 - k]);
        let y = xx[i] + s;
        if (tipo === "valvola") y = this.f.uno(y, c);
        x[i] = mix * y + (1 - mix) * xx[i];
      }
      xx.copyWithin(0, n); dd.copyWithin(0, 4 * n);
    }
    this.f.asciuga();
    this.g = g; this.mix = mix;
  }
}

/** Ritardo puro: tiene in pari chi non satura. */
export class Attesa {
  constructor(p) { this.regola(p); this.i = 0; }
  regola({ campioni }) { if (campioni !== this.n) { this.n = campioni; this.z = [new Float32Array(campioni), new Float32Array(campioni)]; this.i = 0; } }
  passa(canali, n) {
    const N = this.n;
    let i = this.i;
    for (let c = 0; c < canali.length; c++) { const z = this.z[c], x = canali[c]; i = this.i; for (let k = 0; k < n; k++) { const v = z[i]; z[i] = x[k]; x[k] = v; if (++i === N) i = 0; } }
    this.i = i;
  }
}

// ---------------------------------------------------------------- limiter
const METAV = 48, ANTICIPO = 240, TENUTA = 1000, MEDIE = [61, 4], MARGINE = 0.1;
const LAT_BANDE = 120 + ANTICIPO, LAT_UNICO = METAV + ANTICIPO;
export const LAT_LIMITER = LAT_BANDE + LAT_UNICO;      // sempre la stessa: accendere le bande non sposta il suono

const interpolatore = (meta, beta) => [0.25, 0.5, 0.75].map((f) => {
  const h = [];
  for (let k = -METAV + 1; k <= METAV; k++) { const d = k - f; if (Math.abs(d) < meta) h.push([k + METAV - 1, sinc(d) * bessel0(beta * Math.sqrt(Math.max(0, 1 - (d / meta) ** 2)))]); }
  const s = h.reduce((a, [, x]) => a + x, 0);
  return { da: h[0][0], h: Float64Array.from(h, ([, x]) => x / s) };
});
const FASI = [...interpolatore(48, 4), ...interpolatore(24, 6)];
// un picco nascosto fra due campioni ha almeno un vicino sopra la metà (vero fino a 16 kHz): dove non c'è, il conto lungo non serve
const ESAGERA = 2;

class MassimoMobile {
  constructor(n) { this.n = n; this.q = new Float64Array(n + 1); this.t = new Float64Array(n + 1); this.a = 0; this.c = 0; this.i = 0; }
  metti(v) {
    const { q, t } = this, N = this.n + 1, i = this.i++;
    let k = this.a + this.c; if (k >= N) k -= N;                  // k = primo posto libero
    while (this.c) { const j = k ? k - 1 : N - 1; if (q[j] > v) break; k = j; this.c--; }
    q[k] = v; t[k] = i; this.c++;
    if (t[this.a] <= i - this.n) { if (++this.a === N) this.a = 0; this.c--; }
    return q[this.a];
  }
}

/** Dal «quanto serve» (dB) alla riduzione: massimo sui prossimi 5 ms, rilascio, due medie mobili. */
class Discesa {
  constructor() { const m = ANTICIPO / 2 + 1; this.m = m; this.mob = new MassimoMobile(ANTICIPO + 1); this.a = new Float64Array(m); this.b = new Float64Array(m); this.s1 = this.s2 = this.tenuto = this.p = 0; }
  passa(v, cr) {
    const M = this.mob.metti(v), m = this.m, p = this.p;
    let t = Math.max(M, this.tenuto * cr);
    if (t < 1e-6) t = 0;
    this.tenuto = t;
    this.s1 += t - this.a[p]; this.a[p] = t;
    const u = this.s1 / m;
    this.s2 += u - this.b[p]; this.b[p] = u;
    this.p = p + 1 < m ? p + 1 : 0;
    const r = this.s2 / m;
    return r > 1e-6 ? r : 0;
  }
}

/** Linea di ritardo lunga una potenza di due, letta all'indietro. */
class Linea {
  constructor(n) { this.N = 2 ** Math.ceil(Math.log2(n + 1)); this.x = new Float64Array(this.N); this.i = 0; }
  metti(v) { this.i = (this.i + 1) & (this.N - 1); this.x[this.i] = v; }
  prima(k) { return this.x[(this.i - k) & (this.N - 1)]; }
}

/** Inviluppo del picco vero più la trattenuta dei bassi; il valore esce METAV campioni dopo. */
class Inviluppo {
  constructor() {
    this.x = [0, 1].map(() => new Float64Array(4096)); this.w = 2 * METAV; this.prima = 0; this.z = [0, 0]; this.mob = new MassimoMobile(TENUTA);
    this.a = 1 - Math.exp(-2 * Math.PI * 500 / FS);
  }
  /** `soglia`: sotto non importa il valore esatto. */
  passa(campione, canali, soglia) {
    if (this.w === 4096) { for (const x of this.x) x.copyWithin(0, 4096 - 2 * METAV); this.w = 2 * METAV; }
    const w = this.w++;
    for (let c = 0; c < canali; c++) this.x[c][w] = campione[c];
    // fra il campione i-1 e il campione i, dove i = adesso - 47
    let m = 0;
    const base = w - 2 * METAV + 1;
    for (let c = 0; c < canali; c++) {
      const x = this.x[c], v = Math.abs(x[base + METAV - 1]);
      if (v > m) m = v;
      const q = base + METAV - 1, vicino = Math.max(v, Math.abs(x[q - 1]), Math.abs(x[q + 1]), Math.abs(x[q + 2]));
      if (vicino * ESAGERA > soglia) for (let f = 0; f < 6; f++) {
        const { da, h } = FASI[f], o = base + da;
        let s = 0;
        for (let k = 0; k < h.length; k++) s += h[k] * x[o + k];
        if (s < 0) s = -s;
        if (s > m) m = s;
      }
    }
    let fuori = m > this.prima ? m : this.prima;
    this.prima = m;
    let b = 0;
    for (let c = 0; c < canali; c++) {
      this.z[c] += this.a * (this.x[c][base + METAV - 1] - this.z[c]);
      if (Math.abs(this.z[c]) < 1e-25) this.z[c] = 0;
      const a = Math.abs(this.z[c]); if (a > b) b = a;
    }
    b = this.mob.metti(b) * 1.02;
    if (b > fuori) fuori = b;
    return fuori;
  }
}

/** Passa basso di quattro medie mobili (motore: _k_liscia). */
class Liscio {
  constructor(n) { this.n = n; this.g = Array.from({ length: 4 }, () => new Float64Array(n)); this.s = new Float64Array(4); this.p = 0; }
  passa(v) {
    const { n, p } = this;
    for (let k = 0; k < 4; k++) { const g = this.g[k]; this.s[k] += v - g[p]; g[p] = v; v = this.s[k] / n; }
    this.p = p + 1 < n ? p + 1 : 0;
    return v;
  }
}

/** Volume finale e limiter, a banda unica o a tre. Parametri: guadagno_db, tetto_db, rilascio_ms, bande, attivo. Ritardo LAT_LIMITER. */
export class Finale {
  lat = LAT_LIMITER; riduzione = 0; bande = [0, 0, 0]; prima = 0; dopo = 0;
  constructor(p) {
    this.regola(p); this.g = lin(p.guadagno_db); this.acceso = p.attivo ? 1 : 0; this.aBande = p.bande === 3 ? 1 : 0;
    this.ingresso = [0, 1].map(() => new Linea(LAT_BANDE)); this.sotto = [0, 1].map(() => new Liscio(MEDIE[0])); this.mezzo = [0, 1].map(() => new Liscio(MEDIE[1]));
    this.dSotto = [0, 1].map(() => new Linea(ANTICIPO)); this.dMezzo = [0, 1].map(() => new Linea(LAT_BANDE));
    this.inv1 = new Inviluppo(); this.m1 = new Linea(120); this.gravi = new MassimoMobile(TENUTA); this.scende = [0, 1, 2].map(() => new Discesa());
    this.inv2 = new Inviluppo(); this.scende2 = new Discesa(); this.attesa = [0, 1].map(() => new Linea(LAT_UNICO));
    this.k = [0, 1, 2, 3].map(() => new FiltroK()); this.v = [0, 0]; this.y = [0, 0]; this.caldo = 0;
  }
  regola(p) { this.p = p; this.cr = Math.exp(-1 / (p.rilascio_ms * 0.001 * FS)); this.soglia = lin(p.tetto_db - MARGINE); this.ob = lin(p.guadagno_db); }
  passa(canali, n) {
    const { soglia, cr, ob, v, y } = this, C = canali.length, e = [0, 0, 0], accendi = this.p.attivo ? 1 : 0, bande = this.p.bande === 3 ? 1 : 0;
    let massimo = 0, b0 = 0, b1 = 0, b2 = 0, prima = 0, dopo = 0;
    for (let i = 0; i < n; i++) {
      if (this.g !== ob) { this.g += (ob - this.g) * 0.0002; if (Math.abs(ob - this.g) < 1e-5) this.g = ob; }
      if (this.acceso !== accendi) this.acceso = Math.max(0, Math.min(1, this.acceso + (accendi ? 1 : -1) / 960));
      if (this.aBande !== bande) this.aBande = Math.max(0, Math.min(1, this.aBande + (bande ? 1 : -1) / 960));
      for (let c = 0; c < C; c++) { const x = canali[c][i], k = this.k[c].uno(x); prima += k * k; v[c] = x * this.g; this.ingresso[c].metti(v[c]); }
      // ---- primo passo: le tre bande
      let R0 = 0, R1 = 0, R2 = 0;
      for (let c = 0; c < C; c++) { this.dSotto[c].metti(this.sotto[c].passa(v[c])); this.dMezzo[c].metti(this.mezzo[c].passa(v[c])); }
      if (this.aBande > 0 || bande) {
        this.m1.metti(this.inv1.passa(v, C, soglia));
        e[0] = e[1] = e[2] = 1e-12;
        for (let c = 0; c < C; c++) {
          const b = this.dSotto[c].prima(0), a = this.dMezzo[c].prima(114), x = this.ingresso[c].prima(120);
          e[0] = Math.max(e[0], Math.abs(b)); e[1] = Math.max(e[1], Math.abs(a - b)); e[2] = Math.max(e[2], Math.abs(x - a));
        }
        e[0] = this.gravi.metti(e[0]);
        const tot = this.m1.prima(72) / soglia;
        let d0 = 0, d1 = 0, d2 = 0;
        if (tot > 1) {
          const somma = e[0] + e[1] + e[2], resta = somma / tot, piccolo = Math.min(e[0], e[1], e[2]), medio = somma - piccolo - Math.max(e[0], e[1], e[2]);
          const t = 3 * piccolo >= resta ? resta / 3 : piccolo + 2 * medio >= resta ? (resta - piccolo) / 2 : resta - piccolo - medio;
          if (e[0] > t) d0 = dB(e[0] / t); if (e[1] > t) d1 = dB(e[1] / t); if (e[2] > t) d2 = dB(e[2] / t);
        }
        const f = this.acceso * this.aBande;
        R0 = this.scende[0].passa(d0, cr) * f; R1 = this.scende[1].passa(d1, cr) * f; R2 = this.scende[2].passa(d2, cr) * f;
      }
      for (let c = 0; c < C; c++) {
        let x = this.ingresso[c].prima(LAT_BANDE);
        if (R0 + R1 + R2 > 0) { const b = this.dSotto[c].prima(ANTICIPO), a = this.dMezzo[c].prima(ANTICIPO + 114); x = b * lin(-R0) + (a - b) * lin(-R1) + (x - a) * lin(-R2); }
        y[c] = x; this.attesa[c].metti(x);
      }
      // ---- secondo passo: il limiter intero, che garantisce il tetto
      let m = this.inv2.passa(y, C, soglia);
      const R = this.scende2.passa(m > soglia ? dB(m / soglia) : 0, cr) * this.acceso, g = R > 0 ? lin(-R) : 1;
      for (let c = 0; c < C; c++) { const x = this.attesa[c].prima(LAT_UNICO) * g, k = this.k[2 + c].uno(x); dopo += k * k; canali[c][i] = x; }
      if (R0 > b0) b0 = R0; if (R1 > b1) b1 = R1; if (R2 > b2) b2 = R2;
      const tutto = R + Math.max(R0, R1, R2); if (tutto > massimo) massimo = tutto;
    }
    for (const k of this.k) k.asciuga();
    // un canale solo vale per due, come nei misuratori
    this.riduzione = massimo; this.bande = [b0, b1, b2]; this.prima = prima * (C === 1 ? 2 : 1); this.dopo = dopo * (C === 1 ? 2 : 1);
  }
}
