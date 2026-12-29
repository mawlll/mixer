// Parametri del mix con annulla e ripeti.
// I valori non si modificano mai sul posto: ogni cambio rifà solo i rami toccati e condivide il resto con la foto
// precedente. Così la storia costa pochi byte per passo e «è cambiato?» è un confronto fra riferimenti.

const TETTO = 300, UNISCI_MS = 700;

export const prendi = (o, via) => { for (const k of via) o = o?.[k]; return o; };
export function metti(o, via, v, i = 0) {
  if (i === via.length) return v;
  const c = Array.isArray(o) ? o.slice() : { ...o };
  c[via[i]] = metti(o?.[via[i]], via, v, i + 1);
  return c;
}
/** Uguaglianza di valori JSON, veloce sui rami condivisi. */
export function uguali(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== "object" || typeof b !== "object" || !a || !b || Array.isArray(a) !== Array.isArray(b)) return false;
  const k = Object.keys(a);
  return k.length === Object.keys(b).length && k.every((x) => Object.hasOwn(b, x) && uguali(a[x], b[x]));
}

// Bozze: i cambi non salvati, una per versione, nella memoria del browser. Restano le ultime 5; se la memoria è chiusa o piena si va avanti senza.
const BOZZE = 5, SEGNO = "bozza.";
export const bozze = {
  leggi(id) { try { return JSON.parse(localStorage.getItem(SEGNO + id)); } catch { return null; } },
  togli(id) { try { localStorage.removeItem(SEGNO + id); } catch { /* memoria chiusa */ } },
  scrivi(id, bozza) {
    try {
      const altre = Object.keys(localStorage).filter((k) => k.startsWith(SEGNO)).map((k) => k.slice(SEGNO.length)).filter((k) => k !== String(id));
      altre.sort((x, y) => (this.leggi(y)?.quando ?? 0) - (this.leggi(x)?.quando ?? 0)).slice(BOZZE - 1).forEach((k) => this.togli(k));
      localStorage.setItem(SEGNO + id, JSON.stringify(bozza));
    } catch { /* memoria chiusa o piena */ }
  },
};

export class Stato extends EventTarget {
  #passato = []; #futuro = []; #gesto = null; #ultimo = null;
  constructor(radice) { super(); this.radice = this.salvata = radice; }

  leggi(via) { return prendi(this.radice, via); }
  get sporco() { return this.radice !== this.salvata && !uguali(this.radice, this.salvata); }
  get puoAnnullare() { return this.#passato.length > 0; }
  get puoRipetere() { return this.#futuro.length > 0; }
  get prossimoAnnulla() { return this.#passato.at(-1)?.nome; }
  get prossimoRipeti() { return this.#futuro.at(-1)?.nome; }

  /** Trascinamento: fra inizio e fine tutto è UN passo solo. */
  inizia(nome) { this.finisci(); this.#gesto = { nome, prima: this.radice }; }
  finisci() {
    this.#ultimo = null;
    const g = this.#gesto;
    this.#gesto = null;
    if (g && g.prima !== this.radice) { this.#segna(g.prima, g.nome); this.#avvisa(this.radice); }
  }

  /** `chiave` (di solito la via): passi ravvicinati sullo stesso comando, da tastiera, si uniscono. */
  imposta(via, valore, nome) { if (!Object.is(this.leggi(via), valore)) this.applica(metti(this.radice, via, valore), nome, via.join(".")); }
  /** Più cambi in un passo: fai(scrivi, leggi). */
  insieme(nome, fai) {
    let r = this.radice;
    fai((via, v) => { r = metti(r, via, v); }, (via) => prendi(r, via));
    if (!uguali(r, this.radice)) { this.applica(r, nome); return true; }
    return false;
  }
  applica(nuova, nome, chiave = null) {
    const vecchia = this.radice;
    this.radice = nuova;
    if (!this.#gesto) {
      const u = this.#ultimo, ora = performance.now();
      if (chiave && u?.chiave === chiave && ora - u.quando < UNISCI_MS && this.#passato.length) this.#futuro.length = 0;
      else this.#segna(vecchia, nome);
      this.#ultimo = { chiave, quando: ora };
    }
    this.#avvisa(vecchia);
  }
  #segna(prima, nome) {
    this.#passato.push({ radice: prima, nome });
    if (this.#passato.length > TETTO) this.#passato.shift();
    this.#futuro.length = 0;
  }
  annulla() { this.finisci(); this.#salta(this.#passato, this.#futuro); }
  ripeti() { this.finisci(); this.#salta(this.#futuro, this.#passato); }
  #salta(da, a) {
    const p = da.pop();
    if (!p) return;
    const vecchia = this.radice;
    a.push({ radice: vecchia, nome: p.nome });
    this.radice = p.radice;
    this.#ultimo = null;
    this.#avvisa(vecchia);
  }
  /** Apre un'altra versione: storia nuova. */
  sostituisci(radice) {
    const vecchia = this.radice;
    this.#passato.length = this.#futuro.length = 0; this.#gesto = this.#ultimo = null;
    this.radice = this.salvata = radice;
    this.#avvisa(vecchia);
  }
  segnaSalvata(foto = this.radice) { this.salvata = foto; this.#avvisa(this.radice); }

  /** Le tracce del brano sono cambiate (nate, cancellate): si adegua tutta la storia, senza creare un passo. */
  adegua(f) {
    const visti = new Map(), g = (r) => { if (!visti.has(r)) visti.set(r, f(r)); return visti.get(r); };
    const vecchia = this.radice;
    for (const p of [...this.#passato, ...this.#futuro]) p.radice = g(p.radice);
    if (this.#gesto) this.#gesto.prima = g(this.#gesto.prima);
    this.salvata = g(this.salvata);
    this.radice = g(this.radice);
    this.#avvisa(vecchia);
  }
  #avvisa(vecchia) { this.dispatchEvent(new CustomEvent("cambia", { detail: { vecchia, nuova: this.radice } })); }
}
