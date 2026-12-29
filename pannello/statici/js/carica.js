// Invio di file grandi a pezzi, con ripresa: se cade la rete o si ricarica la pagina si riparte da dove il server è arrivato.
import { togli } from "./api.js";

const PEZZO = 32 * 1024 * 1024, TENTATIVI = 5;

export class Invio extends EventTarget {
  stato = "attesa"; inviati = 0; errore = ""; id = null;       // attesa | invio | pausa | finito | errore | annullato
  definitivo = false;                                           // un errore che riprovare non aggiusta
  #x = null; #impronta = null; #giro = 0;
  constructor(progetto, file) { super(); this.progetto = progetto; this.file = file; }
  get frazione() { return this.file.size ? this.inviati / this.file.size : 0; }

  #manda(corpo, offset) {
    return new Promise((ok, no) => {
      const x = (this.#x = new XMLHttpRequest());
      x.open("POST", `/api/progetti/${this.progetto}/carica?nome=${encodeURIComponent(this.file.name)}&totale=${this.file.size}&offset=${offset}&impronta=${this.#impronta}${this.id ? `&id=${this.id}` : ""}`);
      x.upload.onprogress = (e) => { if (corpo.size) { this.inviati = offset + e.loaded; this.#di(); } };
      x.onload = () => { let d = null; try { d = JSON.parse(x.responseText); } catch { /* risposta non nostra */ } ok({ stato: x.status, dati: d }); };
      x.onerror = () => no(new Error("collegamento caduto"));
      x.onabort = () => no(new DOMException("fermato", "AbortError"));
      x.send(corpo);
    });
  }
  /** Chi è questo file: inizio, fine, peso e data. Due esportazioni con lo stesso nome non si mescolano. */
  async #riconosci() {
    const f = this.file, M = 1024 * 1024, pezzi = new Blob([f.slice(0, M), f.slice(Math.max(0, f.size - M)), `${f.size}|${f.lastModified}`]);
    const h = await crypto.subtle.digest("SHA-256", await pezzi.arrayBuffer());
    this.#impronta = [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  #fallito(testo, definitivo) { this.errore = testo; this.definitivo = definitivo; this.#passa("errore"); }
  async parti() {
    if (this.stato === "invio" || this.stato === "finito") return;
    const mio = ++this.#giro;             // pausa e ripresa durante un'attesa: il giro di prima si ferma, non vanno in due
    this.#passa("invio");
    if (!this.file.size) { this.#fallito("il file è vuoto", true); return; }
    try { if (!this.#impronta) await this.#riconosci(); } catch { this.#fallito("il file non si legge: è stato spostato o cambiato, sceglilo di nuovo", true); return; }
    let falliti = 0, da = null;
    while (this.stato === "invio" && mio === this.#giro) {
      try {
        // corpo vuoto con offset 0 = «a che punto siamo?»
        const r = await this.#manda(da === null ? new Blob([]) : this.file.slice(da, da + PEZZO), da ?? 0);
        if (r.dati?.caricamento_id) this.id = r.dati.caricamento_id;
        if (r.stato === 409 && Number.isInteger(r.dati?.ricevuti)) { da = r.dati.ricevuti; if (++falliti > TENTATIVI) throw Object.assign(new Error(r.dati.errore), { definitivo: true }); continue; }
        if (r.stato >= 400) throw Object.assign(new Error(r.dati?.errore ?? `Il server ha risposto ${r.stato}`), { definitivo: r.stato < 500 });
        falliti = 0; da = r.dati.ricevuti; this.inviati = da; this.#di();
        if (r.dati.sorgente) { this.sorgente = r.dati.sorgente; this.#passa("finito"); return; }
      } catch (e) {
        if (e.name === "AbortError") return;
        if (e.definitivo || ++falliti > TENTATIVI) { this.#fallito(e.message, !!e.definitivo); return; }
        await new Promise((f) => setTimeout(f, 1000 * 2 ** falliti));
        da = null;
      }
    }
  }
  pausa() { if (this.stato === "invio") { this.#passa("pausa"); this.#x?.abort(); } }
  async annulla() { const n = this.id; this.#passa("annullato"); this.#x?.abort(); if (n) await togli(`/caricamenti/${n}`).catch(() => {}); }
  #passa(s) { this.stato = s; this.#di(); }
  #di() { this.dispatchEvent(new Event("cambia")); }
}
/** Invii vivi per progetto: cambiando pagina non si fermano. */
export const invii = new Map();
export const inviiAperti = () => [...invii.values()].flat().some((i) => i.stato === "invio" || i.stato === "attesa");
export function accoda(progetto, file) {
  const lista = invii.get(progetto) ?? invii.set(progetto, []).get(progetto), nuovi = [...file].map((f) => new Invio(progetto, f));
  lista.push(...nuovi);
  for (const i of nuovi) i.addEventListener("cambia", () => {
    if (i.stato === "finito") lista.splice(lista.indexOf(i), 1);
    if (i.stato !== "invio") avanti(lista);
  });
  avanti(lista);
  return nuovi;
}
function avanti(lista) { if (!lista.some((i) => i.stato === "invio")) lista.find((i) => i.stato === "attesa")?.parti(); }
