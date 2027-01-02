// Effetti dell'anteprima, un campione per volta: stesse formule del motore (motore/FORMULE.md).
// Nessun accesso al browser: girano nell'AudioWorklet e, per le prove coi vettori, in Node.
// Ogni effetto ha `regola(parametri)` (non azzera lo stato) e `passa(canali, n)`, che lavora sul posto.

const FS = 48000;
export const coef = (ms) => Math.exp(-1 / (ms * 0.001 * FS));
export const lin = (db) => 10 ** (db / 20);
const dB = (a) => 20 * Math.log10(a > 1e-8 ? a : 1e-8);
const Q12 = Math.SQRT1_2, Q24 = [0.5411961001461969, 1.3065629648763764];

export class Biquad {
  constructor(tipo, freq, q = Q12) { this.stato = [[0, 0], [0, 0]]; this.regola(tipo, freq, q); }
  regola(tipo, freq, q = Q12) {
    const w = 2 * Math.PI * Math.min(Math.max(freq, 1), FS * 0.499) / FS, c = Math.cos(w), alfa = Math.sin(w) / (2 * q), a0 = 1 + alfa;
    const alto = tipo === "passa_alto";
    this.b0 = (alto ? 1 + c : 1 - c) / 2 / a0;
    this.b1 = (alto ? -(1 + c) : 1 - c) / a0;
    this.b2 = this.b0; this.a1 = -2 * c / a0; this.a2 = (1 - alfa) / a0;
  }
  uno(x, ch) {
    const z = this.stato[ch], y = this.b0 * x + z[0];
    z[0] = this.b1 * x - this.a1 * y + z[1];
    z[1] = this.b2 * x - this.a2 * y;
    return y;
  }
  /** I numeri minuscoli rallentano il processore: si azzerano una volta per blocco. */
  asciuga() { for (const z of this.stato) for (let i = 0; i < 2; i++) if (z[i] < 1e-30 && z[i] > -1e-30) z[i] = 0; }
}

const picco = (canali, i) => {
  let a = Math.abs(canali[0][i]);
  if (canali.length > 1) { const b = Math.abs(canali[1][i]); if (b > a) a = b; }
  return a;
};

export class Compressore {
  R = 0; riduzione = 0; livello = 0;
  constructor(p) { this.regola(p); this.trucco = p.trucco_db; this.mix = p.mix; }
  regola(p) {
    this.p = p; this.s = 1 - 1 / p.rapporto; this.ca = coef(p.attacco_ms); this.cr = coef(p.rilascio_ms);
    // passa alto a 12 dB/ottava solo per il rivelatore: 0 o campo mancante = ascolta tutto
    const hz = p.ascolta_da_hz ?? 0;
    if (!(hz > 0)) this.f = null; else if (this.f) this.f.regola("passa_alto", hz); else this.f = new Biquad("passa_alto", hz);
  }
  /** `chiave`: canali di un'altra traccia che comandano la riduzione al posto di questi. */
  passa(canali, n, chiave = canali) {
    const { soglia_db: T, ginocchio_db: k } = this.p, { s, ca, cr } = this, tr = this.p.trucco_db, mx = this.p.mix, f = this.f;
    let { R, trucco, mix } = this, massimo = 0, livello = 0;
    for (let i = 0; i < n; i++) {
      let a = 0;
      if (f) for (let c = 0; c < chiave.length; c++) { const m = Math.abs(f.uno(chiave[c][i], c)); if (m > a) a = m; }
      else a = picco(chiave, i);
      const o = dB(a) - T;
      const r = 2 * o <= -k ? 0 : 2 * o < k ? s * (o + k / 2) ** 2 / (2 * k) : s * o;
      R = r + (R - r) * (r > R ? ca : cr);
      if (R > massimo) massimo = R;
      if (a > livello) livello = a;
      // recupero e miscela scivolano in pochi millisecondi: girare la manopola non fa scatti
      if (trucco !== tr) { trucco += (tr - trucco) * 0.005; if (Math.abs(tr - trucco) < 1e-4) trucco = tr; }
      if (mix !== mx) { mix += (mx - mix) * 0.005; if (Math.abs(mx - mix) < 1e-5) mix = mx; }
      const g = mix * lin(trucco - R) + 1 - mix;
      for (const c of canali) c[i] *= g;
    }
    f?.asciuga();
    this.R = R < 1e-20 ? 0 : R; this.trucco = trucco; this.mix = mix; this.riduzione = massimo; this.livello = dB(livello);
  }
}
/** Riduzione statica in dB per un ingresso in dB: serve a disegnare la curva. */
export function riduzioneStatica(p, ingresso) {
  const o = ingresso - p.soglia_db, k = p.ginocchio_db, s = 1 - 1 / p.rapporto;
  return 2 * o <= -k ? 0 : 2 * o < k ? s * (o + k / 2) ** 2 / (2 * k) : s * o;
}

export class Gate {
  inv = 0; aperto = false; conta = 0; riduzione = 0; livello = -160;
  constructor(p) { this.regola(p); this.g = -p.riduzione_db; }
  regola(p) { this.p = p; this.H = Math.round(p.tenuta_ms * 48); this.ca = coef(p.attacco_ms); this.cr = coef(p.rilascio_ms); }
  passa(canali, n) {
    const { soglia_db: T, riduzione_db: rid } = this.p, { H, ca, cr } = this, ci = coef(10);
    let { inv, aperto, conta, g } = this, minimo = 0;
    for (let i = 0; i < n; i++) {
      const a = picco(canali, i);
      inv = Math.max(a, inv * ci);
      const d = dB(inv);
      if (d > T) { aperto = true; conta = H; }
      else if (aperto) { if (d >= T - 3) conta = H; else if (conta > 0) conta--; else aperto = false; }
      const ob = aperto ? 0 : -rid;
      g = ob + (g - ob) * (ob > g ? ca : cr);
      if (g < minimo) minimo = g;
      const l = lin(g);
      for (const c of canali) c[i] *= l;
    }
    this.inv = inv < 1e-20 ? 0 : inv; this.aperto = aperto; this.conta = conta; this.g = g; this.riduzione = -minimo; this.livello = dB(inv);
  }
}

export class DeEsser {
  R = 0; riduzione = 0; livello = -160;
  // il rivelatore ascolta un passa alto a 12 dB/ottava; il taglio usa la divisione del primo ordine (basso + alto = segnale)
  constructor(p) { this.f = new Biquad("passa_alto", p.freq); this.regola(p); this.z = [0, 0]; }
  regola(p) {
    this.p = p; this.f.regola("passa_alto", p.freq); this.ca = coef(1); this.cr = coef(60);
    const t = Math.tan(Math.PI * p.freq / FS);
    this.b = 1 / (1 + t); this.a1 = (t - 1) / (t + 1);
  }
  passa(canali, n) {
    const { soglia_db: T, max_db: M } = this.p, { f, ca, cr, z, b, a1 } = this;
    let R = this.R, massimo = 0, livello = 0;
    for (let i = 0; i < n; i++) {
      let a = 0;
      for (let c = 0; c < canali.length; c++) { const m = Math.abs(f.uno(canali[c][i], c)); if (m > a) a = m; }
      const r = Math.min(M, 0.75 * Math.max(0, dB(a) - T));
      R = r + (R - r) * (r > R ? ca : cr);
      if (R > massimo) massimo = R;
      if (a > livello) livello = a;
      const g = lin(-R);
      for (let c = 0; c < canali.length; c++) {
        const x = canali[c][i], alta = b * x + z[c];
        z[c] = -b * x - a1 * alta;
        canali[c][i] = x - alta + alta * g;
      }
    }
    f.asciuga();
    for (let c = 0; c < 2; c++) if (Math.abs(z[c]) < 1e-30) z[c] = 0;
    this.R = R < 1e-20 ? 0 : R; this.riduzione = massimo; this.livello = dB(livello);
  }
}

/** Bande dell'equalizzatore che si muovono da sole: x + (g-1) * zona. Parametri: elenco di bande (solo quelle con din_db). */
export class EqDinamico {
  riduzione = 0; livello = -160; bande = []; mosse = [];
  constructor(p) { this.regola(p); }
  regola(p) {
    this.bande = p.map((b, i) => {
      const w = 2 * Math.PI * b.freq / FS, t = Math.tan(Math.PI * Math.min(b.freq, FS * 0.499) / FS), alfa = Math.sin(w) / (2 * b.q);
      const c = b.tipo === "campana" ? [alfa / (1 + alfa), 0, -alfa / (1 + alfa), -2 * Math.cos(w) / (1 + alfa), (1 - alfa) / (1 + alfa)]
        : b.tipo === "scaffale_basso" ? [t / (1 + t), t / (1 + t), 0, (t - 1) / (t + 1), 0] : [1 / (1 + t), -1 / (1 + t), 0, (t - 1) / (t + 1), 0];
      const era = this.bande[i];
      return { c, T: b.soglia_db, M: Math.abs(b.din_db), segno: b.din_db > 0 ? 1 : -1, ca: coef(Math.max(5, 1000 / b.freq)), z: era?.z ?? [0, 0, 0, 0], R: era?.R ?? 0 };
    });
  }
  passa(canali, n) {
    const cr = coef(120);
    this.mosse = [];
    for (const b of this.bande) {
      const [b0, b1, b2, a1, a2] = b.c, { z, T, M, segno, ca } = b, C = canali.length;
      let R = b.R, massimo = 0, y0 = 0, y1 = 0;
      for (let i = 0; i < n; i++) {
        let a = 0;
        for (let c = 0; c < C; c++) {
          const x = canali[c][i], y = b0 * x + z[2 * c];
          z[2 * c] = b1 * x - a1 * y + z[2 * c + 1]; z[2 * c + 1] = b2 * x - a2 * y;
          if (c) y1 = y; else y0 = y;
          const v = y < 0 ? -y : y; if (v > a) a = v;
        }
        const r = Math.min(M, 0.75 * Math.max(0, dB(a) - T));
        R = r + (R - r) * (r > R ? ca : cr);
        if (R > massimo) massimo = R;
        if (R > 1e-9) { const k = lin(segno * R) - 1; canali[0][i] += k * y0; if (C > 1) canali[1][i] += k * y1; }
      }
      for (let k = 0; k < 4; k++) if (Math.abs(z[k]) < 1e-30) z[k] = 0;
      b.R = R < 1e-20 ? 0 : R; this.mosse.push(segno * massimo);
    }
  }
}

/** Larghezza e «mono sotto»: tocca solo la differenza fra i canali. In mono non fa niente. */
export class Campo {
  constructor(p) { this.f = Q24.map((q) => new Biquad("passa_alto", 100, q)); this.regola(p); this.w = this.obiettivo; }
  regola(p) {
    this.obiettivo = p.larghezza ?? 1; this.hz = p.mono_sotto_hz ?? 0;
    if (this.hz > 0) this.f.forEach((f, i) => f.regola("passa_alto", this.hz, Q24[i]));
  }
  passa(canali, n) {
    if (canali.length < 2) return;
    const [L, R] = canali, [f1, f2] = this.f, ob = this.obiettivo, taglia = this.hz > 0;
    let w = this.w;
    for (let i = 0; i < n; i++) {
      if (w !== ob) { w += (ob - w) * 0.005; if (Math.abs(ob - w) < 1e-6) w = ob; }
      const M = (L[i] + R[i]) / 2;
      let S = (L[i] - R[i]) / 2 * w;
      if (taglia) S = f2.uno(f1.uno(S, 0), 0);
      L[i] = M + S; R[i] = M - S;
    }
    f1.asciuga(); f2.asciuga();
    this.w = w;
  }
}

/** Eco: esce solo il suono trattato, già col suo livello. Sempre due canali. */
export class Eco {
  constructor(p) {
    this.linea = [new Float64Array(96001), new Float64Array(96001)]; this.n = 0;
    this.f = new Biquad("passa_basso", p.lpf_hz); this.regola(p); this.livello = this.obiettivo;
  }
  regola(p) {
    this.p = p; this.D = Math.max(1, Math.round(p.tempo_ms * 48)); this.f.regola("passa_basso", p.lpf_hz);
    this.obiettivo = p.livello_db <= -60 ? 0 : lin(p.livello_db);
  }
  passa(canali, n) {
    const [L, R] = canali, [wL, wR] = this.linea, N = wL.length, { D, f, obiettivo } = this, { ripetizioni: rip, pingpong } = this.p;
    let { n: k, livello } = this;
    for (let i = 0; i < n; i++) {
      if (livello !== obiettivo) { livello += (obiettivo - livello) * 0.005; if (Math.abs(obiettivo - livello) < 1e-6) livello = obiettivo; }
      const j = (k - D + N) % N, eL = f.uno(wL[j], 0), eR = f.uno(wR[j], 1);
      if (pingpong) { wL[k] = (L[i] + R[i]) / 2 + rip * eR; wR[k] = eL; }
      else { wL[k] = L[i] + rip * eL; wR[k] = R[i] + rip * eR; }
      L[i] = eL * livello; R[i] = eR * livello;
      k = (k + 1) % N;
    }
    f.asciuga();
    this.n = k; this.livello = livello;
  }
}

// ---------------------------------------------------------------- impulso del riverbero
function* caso(seme) {
  let a = seme;
  for (;;) {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    yield ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
}
const COLPI = [[0.0079, 0.0131, 0.0193, 0.0277, 0.0389], [0.0097, 0.0151, 0.0223, 0.0311, 0.0431]], FORZA = [1.5, -1.2, 1, -0.8, 0.6];

/** [sinistro, destro]: energia 1 per canale, predelay compreso, senza livello. */
export function impulsoRiverbero(p) {
  const n = Math.ceil(Math.min(10, 1.2 * p.decadimento_s) * FS), davanti = Math.round(p.predelay_ms * 48);
  return [1, 2].map((seme, canale) => {
    const h = new Float64Array(n), u = caso(seme), basso = new Biquad("passa_basso", p.smorzamento_hz);
    // decadimenti per moltiplicazione, riallineati ogni 4096 campioni: niente potenza a ogni campione
    const kB = 10 ** (-3 / (p.decadimento_s * FS)), kA = 10 ** (-3 / (0.35 * p.decadimento_s * FS));
    let gB = 1, gA = 1;
    for (let i = 0; i < n; i++) {
      if (i % 4096 === 0) { gB = 10 ** (-3 * i / (p.decadimento_s * FS)); gA = 10 ** (-3 * i / (0.35 * p.decadimento_s * FS)); }
      const r = 2 * u.next().value - 1, b = basso.uno(r, 0);
      h[i] = b * gB + (r - b) * gA;
      gB *= kB; gA *= kA;
    }
    if (p.tipo === "sala") for (let i = 0; i < Math.min(n, 0.03 * FS); i++) h[i] *= Math.min(1, i / FS / 0.03);
    if (p.tipo === "stanza") COLPI[canale].forEach((t, i) => { const j = Math.round(t * FS); if (j < n) h[j] += FORZA[i]; });
    const alto = new Biquad("passa_alto", p.hpf_hz), fuori = new Float32Array(davanti + n);
    let e = 0;
    for (let i = 0; i < n; i++) { h[i] = alto.uno(h[i], 0); e += h[i] * h[i]; }
    const g = 1 / Math.sqrt(e || 1);
    for (let i = 0; i < n; i++) fuori[davanti + i] = h[i] * g;
    return fuori;
  });
}

// ---------------------------------------------------------------- volume
/** Automazione in dB al tempo t (retta in dB fra i punti). */
export function automazioneDb(punti, t) {
  if (!punti.length) return 0;
  if (t <= punti[0].t) return punti[0].db;
  let a = 0, b = punti.length - 1;
  if (t >= punti[b].t) return punti[b].db;
  while (b - a > 1) { const m = (a + b) >> 1; if (punti[m].t <= t) a = m; else b = m; }
  return punti[a].db + (punti[b].db - punti[a].db) * (t - punti[a].t) / (punti[b].t - punti[a].t);
}
export const guadagno = (db) => (db <= -60 ? 0 : lin(db));

// ---------------------------------------------------------------- volume percepito (BS.1770)
/** Filtro K a 48 kHz, coefficienti della norma. */
export class FiltroK {
  z = [0, 0, 0, 0];
  uno(x) {
    const z = this.z, y = 1.53512485958697 * x + z[0];
    z[0] = -2.69169618940638 * x + 1.69065929318241 * y + z[1];
    z[1] = 1.19839281085285 * x - 0.73248077421585 * y;
    const w = y + z[2];
    z[2] = -2 * y + 1.99004745483398 * w + z[3];
    z[3] = y - 0.99007225036621 * w;
    return w;
  }
  asciuga() { for (let i = 0; i < 4; i++) if (Math.abs(this.z[i]) < 1e-30) this.z[i] = 0; }
}
const volumeDi = (ms) => -0.691 + 10 * Math.log10(ms);
/** LUFS integrato (blocchi da 400 ms ogni 100, soglie -70 e relativa -10). null = silenzio. */
export function lufs(canali) {
  const passo = FS / 10, n = canali[0].length, quanti = Math.floor(n / passo), decimi = new Float64Array(quanti);
  for (const c of canali.length > 1 ? canali.slice(0, 2) : [canali[0], canali[0]]) {
    const k = new FiltroK();
    for (let b = 0, i = 0; b < quanti; b++) { let s = 0; for (const f = i + passo; i < f; i++) { const y = k.uno(c[i]); s += y * y; } decimi[b] += s / passo; }
  }
  const blocchi = [];
  for (let b = 0; b + 4 <= quanti; b++) blocchi.push((decimi[b] + decimi[b + 1] + decimi[b + 2] + decimi[b + 3]) / 4);
  const media = (v) => v.reduce((a, x) => a + x, 0) / v.length;
  let vivi = blocchi.filter((x) => volumeDi(x) > -70);
  if (!vivi.length) return null;
  const soglia = volumeDi(media(vivi)) - 10;
  vivi = vivi.filter((x) => volumeDi(x) > soglia);
  return vivi.length ? volumeDi(media(vivi)) : null;
}
