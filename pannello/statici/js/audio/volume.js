// Il volume finale dell'anteprima e la curva di «abbina». Niente browser: si prova in Node.
const GUADAGNO_MAX = 40, SPINTA_MAX = 20;
const media = (v) => v.reduce((a, x) => a + x, 0) / v.length, inDb = (m) => -0.691 + 10 * Math.log10(m);

/** LUFS con le soglie della norma da una fila di energie (una ogni 32 ms circa); null = silenzio. */
export function lufsDa(energie) {
  const b = [];
  for (let i = 12; i <= energie.length; i += 3) b.push(media(energie.slice(i - 12, i)));
  const forti = b.filter((x) => x > 1.172e-7);
  if (!forti.length) return null;
  const s = media(forti) / 10;
  return inDb(media(forti.filter((x) => x > s)));
}

/** Cerca il guadagno che porta il brano al volume voluto, ascoltando solo il tratto che suona.
 *  `noto`: guadagno della resa di questi stessi parametri, che vince sempre. `scarto`: di quanto il brano intero è più
 *  forte del tratto (dB, stimato dalle forme d'onda): un'introduzione piano deve restare piano. */
export class VolumeFinale {
  db = 0; noto = null; scarto = 0; stimato = true; #p = []; #d = []; #g = []; #sentito = 0;
  riparti() { this.#p = []; this.#d = []; this.#g = []; this.#sentito = 0; }
  /** r = {prima, dopo, guadagno} ogni 32 ms. Torna vero se il guadagno è cambiato. */
  senti(r, voluto) {
    const era = this.db;
    this.stimato = this.noto === null && voluto !== null;
    if (voluto === null) this.db = 0;
    else if (this.noto !== null) this.db = this.noto;
    else {
      this.#p.push(r.prima); this.#d.push(r.dopo); this.#g.push(r.prima * r.guadagno ** 2); this.#sentito++;
      if (this.#p.length > 640) { this.#p.shift(); this.#d.shift(); this.#g.shift(); }              // gli ultimi 20 secondi
      if (this.#sentito < 24 || this.#sentito % 4) return false;
      const p = lufsDa(this.#p), g = lufsDa(this.#g), d = lufsDa(this.#d);
      if (p === null) return false;
      // quello che il limiter mangia si rimette, come fa il motore
      const perso = g === null || d === null ? 0 : Math.max(0, Math.min(SPINTA_MAX, g - d));
      const meta = Math.min(GUADAGNO_MAX, voluto - this.scarto - p + Math.min(perso, SPINTA_MAX));
      // all'inizio ci arriva in fretta, poi si muove piano: chi alza un fader deve sentirlo
      const passo = this.#sentito < 90 ? 3 : 0.2;
      this.db += Math.max(-passo, Math.min(passo, meta - this.db));
    }
    return Math.abs(this.db - era) > 0.01;
  }
}

/** Da {freq, db, livello_db} della resa al filtro a fase lineare (motore: master._fir), col livello dentro. */
export function curvaAbbina(c, intensita) {
  const N = 8192, M = 4097, k = (c.intensita ?? intensita) > 0 ? intensita / (c.intensita ?? intensita) : 0, lf = c.freq.map((f) => Math.log2(f));
  const ampiezza = new Float64Array(N / 2 + 1);
  for (let i = 0, j = 0; i <= N / 2; i++) {
    const f = Math.log2(Math.max(1, i * 48000 / N));
    while (j < lf.length - 2 && f > lf[j + 1]) j++;
    const u = Math.min(1, Math.max(0, (f - lf[j]) / (lf[j + 1] - lf[j])));
    ampiezza[i] = 10 ** ((c.db[j] + (c.db[j + 1] - c.db[j]) * u) * k / 20);
  }
  const cos = Float64Array.from({ length: N }, (_, i) => Math.cos(2 * Math.PI * i / N)), h = new Float32Array(M), g = 10 ** ((c.livello_db ?? 0) * k / 20);
  for (let n = 0; n <= M >> 1; n++) {
    let s = ampiezza[0] + ampiezza[N / 2] * (n & 1 ? -1 : 1);
    for (let i = 1, q = n; i < N / 2; i++, q = (q + n) & (N - 1)) s += 2 * ampiezza[i] * cos[q];
    const u = 2 * Math.PI * ((M >> 1) + n) / (M - 1), v = s / N * g * (0.42 - 0.5 * Math.cos(u) + 0.08 * Math.cos(2 * u));
    h[(M >> 1) + n] = v; h[(M >> 1) - n] = v;
  }
  return h;
}
