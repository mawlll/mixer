// Coefficienti RBJ (come comune/filtri.py) per disegnare la curva. A suonare ci pensa BiquadFilterNode, che usa gli stessi.
export const Q_FILTRO = { 12: [Math.SQRT1_2], 24: [0.5411961001461969, 1.3065629648763764] };
export const NODO = { campana: "peaking", scaffale_basso: "lowshelf", scaffale_alto: "highshelf", notch: "notch", passa_alto: "highpass", passa_basso: "lowpass" };

export function biquad(tipo, freq, gain = 0, q = 1, fs = 48000) {
  const w = 2 * Math.PI * Math.min(Math.max(freq, 1), fs * 0.499) / fs, c = Math.cos(w), sen = Math.sin(w), A = 10 ** (gain / 40), al = sen / (2 * q);
  let b, a;
  if (tipo === "campana") { b = [1 + al * A, -2 * c, 1 - al * A]; a = [1 + al / A, -2 * c, 1 - al / A]; }
  else if (tipo === "notch") { b = [1, -2 * c, 1]; a = [1 + al, -2 * c, 1 - al]; }
  else if (tipo === "passa_alto") { b = [(1 + c) / 2, -(1 + c), (1 + c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
  else if (tipo === "passa_basso") { b = [(1 - c) / 2, 1 - c, (1 - c) / 2]; a = [1 + al, -2 * c, 1 - al]; }
  else {
    const s = tipo === "scaffale_basso" ? 1 : -1, r = Math.SQRT2 * Math.sqrt(A) * sen;
    b = [A * (A + 1 - s * (A - 1) * c + r), s * 2 * A * (A - 1 - s * (A + 1) * c), A * (A + 1 - s * (A - 1) * c - r)];
    a = [A + 1 + s * (A - 1) * c + r, -s * 2 * (A - 1 + s * (A + 1) * c), A + 1 + s * (A - 1) * c - r];
  }
  return [b[0] / a[0], b[1] / a[0], b[2] / a[0], a[1] / a[0], a[2] / a[0]];
}
export function rispostaDb([b0, b1, b2, a1, a2], f, fs = 48000) {
  const w = 2 * Math.PI * f / fs, c1 = Math.cos(w), c2 = Math.cos(2 * w), s1 = Math.sin(w), s2 = Math.sin(2 * w);
  const n = (b0 + b1 * c1 + b2 * c2) ** 2 + (b1 * s1 + b2 * s2) ** 2, d = (1 + a1 * c1 + a2 * c2) ** 2 + (a1 * s1 + a2 * s2) ** 2;
  return 10 * Math.log10(Math.max(n / d, 1e-20));
}
/** Tutti i filtri accesi di un canale, come coefficienti: bande dell'eq più taglia bassi e taglia alti se ci sono. */
export function filtriDi(p) {
  const f = p.eq.filter((b) => b.attivo).map((b) => biquad(b.tipo, b.freq, b.gain_db, b.q));
  for (const [k, tipo] of [["hpf", "passa_alto"], ["lpf", "passa_basso"]]) if (p[k]?.attivo) for (const q of Q_FILTRO[p[k].pendenza]) f.push(biquad(tipo, p[k].freq, 0, q));
  return f;
}
