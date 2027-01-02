// Chiamate al server e avanzamento dei lavori (SSE). Un solo posto per gli errori: `ErroreApi.message` si mostra così com'è.

export class ErroreApi extends Error {
  constructor(testo, stato = 0, corpo = null) { super(testo); this.stato = stato; this.corpo = corpo; }
}

function spiega(stato, corpo) {
  const righe = (corpo?.errori ?? []).slice(0, 4).map((e) => `${e.campo ? e.campo + ": " : ""}${e.errore}`);
  const base = corpo?.errore || (stato === 413 ? "Troppo grande" : `Il server ha risposto con un errore (${stato})`);
  return righe.length && !base.includes(righe[0]) ? `${base} (${righe.join("; ")})` : base;
}

export async function chiama(metodo, via, corpo, { segnale } = {}) {
  let r;
  try {
    r = await fetch(`/api${via}`, { method: metodo, signal: segnale, headers: corpo === undefined ? {} : { "Content-Type": "application/json" },
      body: corpo === undefined ? undefined : JSON.stringify(corpo) });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ErroreApi("Il programma non risponde: controlla che mixaggio_pannello sia acceso");
  }
  if (r.headers.get("content-type")?.startsWith("text/html")) { location.reload(); throw new ErroreApi("Sessione finita: rientra"); }      // da internet, a sessione scaduta
  const dati = await r.json().catch(() => null);
  if (!r.ok) throw new ErroreApi(spiega(r.status, dati), r.status, dati);
  return dati;
}
export const leggi = (via, o) => chiama("GET", via, undefined, o);
export const crea = (via, corpo = {}) => chiama("POST", via, corpo);
export const cambia = (via, corpo) => chiama("PATCH", via, corpo);
export const manda = (via, corpo) => chiama("PUT", via, corpo);
export const togli = (via) => chiama("DELETE", via);

/** Byte grezzi (audio). `intervallo` = [primo, ultimo compreso]: senza 206 è un errore, non un file intero per sbaglio. */
export async function byte(via, { segnale, intervallo } = {}) {
  const r = await fetch(`/api${via}`, { signal: segnale, headers: intervallo ? { Range: `bytes=${intervallo[0]}-${intervallo[1]}` } : {} });
  if (!r.ok) throw new ErroreApi(spiega(r.status, await r.json().catch(() => null)), r.status);
  if (intervallo && r.status !== 206) throw new ErroreApi("Il server non manda il file a pezzi");
  return r.arrayBuffer();
}

let schemaPronto = null;
export const schema = () => (schemaPronto ??= leggi("/schema").catch((e) => { schemaPronto = null; throw e; }));
export async function sorgentiDi(progettoId) { return leggi(`/progetti/${progettoId}/sorgenti`); }

// ---------------------------------------------------------------- lavori in tempo reale
export const NOMI_LAVORI = { analizza_sorgente: "Analisi", trova_brani: "Ricerca dei brani", crea_brano: "Creazione del brano", separa: "Separazione delle parti",
  pulisci: "Pulizia", sottrai: "Sottrazione", automix: "Mix automatico", rendi: "Resa", esporta: "Esportazione",
  dividi_canali: "Divisione dei canali", dividi_stereo: "Sinistra e destra", converti: "Conversione", disco: "Disco" };
export const STATI_LAVORI = { in_coda: "in coda", in_corso: "in corso", in_attesa: "in attesa", fatto: "fatto", errore: "errore", annullato: "annullato" };
export const aperto = (l) => ["in_coda", "in_corso", "in_attesa"].includes(l.stato);

class Lavori extends EventTarget {
  aperti = new Map();
  operaioVivo = true;
  collegato = true;
  #flusso = null; #sonno = 0; #persoDa = Date.now(); #attesa = 2000;
  /** Il browser concede sei collegamenti in tutto: una finestra nascosta lascia il suo, e tornando si rimette in pari. */
  avvia() {
    if (!document.hidden) this.#apri();
    document.addEventListener("visibilitychange", () => {
      clearTimeout(this.#sonno);
      if (document.hidden) this.#sonno = setTimeout(() => { if (!this.#flusso) return; if (this.collegato) this.#persoDa = Date.now(); this.#flusso.close(); this.#flusso = null; }, 5000);
      else if (!this.#flusso) { this.#apri(); if (this.collegato) this.riallinea(this.#persoDa); }
    });
  }
  #apri() {
    const s = (this.#flusso = new EventSource("/api/eventi"));
    s.addEventListener("open", () => { this.#attesa = 2000; if (!this.collegato) { this.collegato = true; this.riallinea(this.#persoDa); } });
    s.addEventListener("error", () => {
      if (this.collegato) { this.collegato = false; this.#persoDa = Date.now() - 5000; this.#manda("stato"); }
      if (s.readyState !== EventSource.CLOSED || s !== this.#flusso) return;
      // a una risposta diversa da 200 (riavvio, tunnel, sessione scaduta) il browser si arrende: si riprova da qui
      this.#flusso = null;
      setTimeout(() => { if (!this.#flusso && !document.hidden) this.#apri(); }, this.#attesa);
      this.#attesa = Math.min(30000, this.#attesa * 2);
    });
    s.addEventListener("stato", (e) => { this.operaioVivo = JSON.parse(e.data).operaio_vivo !== false; this.#manda("stato"); });
    s.addEventListener("lavoro", (e) => this.ricevi(JSON.parse(e.data)));
  }
  /** Dopo un'interruzione: quello che credevamo aperto potrebbe essere finito senza che lo sapessimo. */
  async riallinea(da = Infinity) {
    try { for (const l of (await leggi("/lavori")).reverse()) if (this.aperti.has(l.id) || aperto(l) || (l.finito ?? 0) * 1000 >= da) this.ricevi(l); } catch { /* ci riprova il prossimo collegamento */ }
    this.#manda("stato");
  }
  ricevi(l) {
    const prima = this.aperti.get(l.id);
    if (prima && prima.rev > l.rev) return;
    if (aperto(l)) this.aperti.set(l.id, l); else this.aperti.delete(l.id);
    this.#manda("lavoro", l);
    if (!aperto(l) && prima) this.#manda("chiuso", l);
  }
  async accoda(tipo, parametri) { const l = await crea("/lavori", { tipo, ...parametri }); this.ricevi(l); return l; }
  #manda(nome, detail) { this.dispatchEvent(new CustomEvent(nome, { detail })); }
}
export const lavori = new Lavori();
