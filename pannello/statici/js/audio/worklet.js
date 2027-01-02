// Processori dell'anteprima (filo audio). I conti stanno in dinamica.js.
import { Compressore, Gate, DeEsser, EqDinamico, Campo, Eco, FiltroK } from "./dinamica.js";
import { Finale, Saturazione } from "./finale.js";

const ZERI = [new Float32Array(128)];
const FABBRICA = { gate: Gate, eqdin: EqDinamico, compressore: Compressore, deesser: DeEsser, saturazione: Saturazione, campo: Campo, eco: Eco };

/** Uno o più effetti in fila, nell'ordine di `blocchi`. Il secondo ingresso è la traccia che comanda il compressore (`comando_id`). Messaggio {nome: parametri|null}: null o attivo=false = spento. */
registerProcessor("mixaggio-effetti", class extends AudioWorkletProcessor {
  constructor({ processorOptions: o }) {
    super();
    this.ordine = o.blocchi; this.vivi = {}; this.conta = 0; this.punte = {}; this.finito = false;
    const regola = (m) => {
      if (m.fine) { this.finito = true; return; }
      for (const [k, p] of Object.entries(m)) {
        if (!p || p.attivo === false) delete this.vivi[k];
        else if (this.vivi[k]) this.vivi[k].regola(p);
        else this.vivi[k] = new FABBRICA[k](p);
      }
    };
    regola(o.parametri);
    this.port.onmessage = (e) => regola(e.data);
  }
  process([entra, chiave], [esce]) {
    if (this.finito) return false;
    const muto = entra.length === 0;
    // senza ingresso si continua a zero: code di eco e rilasci devono finire da soli
    for (let c = 0; c < esce.length; c++) if (muto) esce[c].fill(0); else esce[c].set(entra[Math.min(c, entra.length - 1)]);
    for (const k of this.ordine) {
      const v = this.vivi[k];
      v?.passa(esce, esce[0].length, k === "compressore" && v.p.comando_id ? (chiave?.length ? chiave : ZERI) : undefined);
    }
    for (const k of this.ordine) {
      const v = this.vivi[k];
      if (v?.riduzione === undefined) continue;
      const p = (this.punte[k] ??= { riduzione: 0, livello: -160 });
      if (v.riduzione > p.riduzione) p.riduzione = v.riduzione;
      if (v.livello > p.livello) p.livello = v.livello;
      if (v.mosse) p.mosse = v.mosse;
    }
    if (++this.conta >= 12) {
      this.conta = 0;
      if (Object.keys(this.punte).length) { this.port.postMessage(this.punte); this.punte = {}; }
    }
    return true;
  }
});

/** Volume finale e limiter. Racconta ogni 32 ms: riduzione massima, riduzione per banda, energia K prima del guadagno e all'uscita. */
registerProcessor("mixaggio-finale", class extends AudioWorkletProcessor {
  constructor({ processorOptions: o }) {
    super();
    this.e = new Finale(o.parametri); this.finito = false; this.azzera();
    this.port.onmessage = ({ data: m }) => { if (m.fine) this.finito = true; else this.e.regola(m); };
  }
  azzera() { this.n = 0; this.r = { riduzione: 0, bande: [0, 0, 0], prima: 0, dopo: 0, guadagno: 0 }; }
  process([entra], [esce]) {
    if (this.finito) return false;
    for (let c = 0; c < esce.length; c++) if (entra.length) esce[c].set(entra[Math.min(c, entra.length - 1)]); else esce[c].fill(0);
    const { e, r } = this;
    e.passa(esce, esce[0].length);
    r.riduzione = Math.max(r.riduzione, e.riduzione); r.prima += e.prima; r.dopo += e.dopo;
    for (let k = 0; k < 3; k++) r.bande[k] = Math.max(r.bande[k], e.bande[k]);
    if ((this.n += 128) >= 1536) { r.prima /= this.n; r.dopo /= this.n; r.guadagno = e.g; this.port.postMessage(r); this.azzera(); }
    return true;
  }
});

/** Un ingresso per canale del banco: picco e valore efficace, sinistra e destra. Dell'ultimo (master) anche la correlazione e, in fondo, l'energia pesata K. */
registerProcessor("mixaggio-misura", class extends AudioWorkletProcessor {
  constructor({ numberOfInputs: n }) {
    super();
    this.n = n; this.v = new Float32Array(n * 4 + 2); this.incrocio = 0; this.campioni = 0; this.k = [new FiltroK(), new FiltroK()]; this.finito = false;
    this.port.onmessage = () => { this.finito = true; };
  }
  process(ingressi) {
    if (this.finito) return false;
    const v = this.v;
    for (let i = 0; i < this.n; i++) for (let c = 0; c < 2; c++) {
      const x = ingressi[i][Math.min(c, ingressi[i].length - 1)];
      if (!x) continue;
      let p = v[i * 4 + c], s = 0;
      for (let j = 0; j < x.length; j++) { const a = x[j] < 0 ? -x[j] : x[j]; if (a > p) p = a; s += a * a; }
      v[i * 4 + c] = p; v[i * 4 + 2 + c] += s;
    }
    const m = ingressi[this.n - 1], sin = m[0], des = m[Math.min(1, m.length - 1)];
    if (sin) for (let j = 0; j < sin.length; j++) this.incrocio += sin[j] * des[j];
    for (let c = 0; c < 2; c++) {
      const x = m[Math.min(c, m.length - 1)];
      if (x) for (let j = 0; j < x.length; j++) { const y = this.k[c].uno(x[j]); v[this.n * 4 + 1] += y * y; }
      this.k[c].asciuga();
    }
    this.campioni += 128;
    if (this.campioni >= 1536) {
      const u = (this.n - 1) * 4, forza = Math.sqrt(v[u + 2] * v[u + 3]);
      v[this.n * 4] = forza > 1e-6 ? this.incrocio / forza : 0; this.incrocio = 0;
      for (let i = 0; i < this.n; i++) for (let c = 2; c < 4; c++) v[i * 4 + c] = Math.sqrt(v[i * 4 + c] / this.campioni);
      v[this.n * 4 + 1] /= this.campioni;
      this.port.postMessage(v.slice());
      v.fill(0); this.campioni = 0;
    }
    return true;
  }
});
