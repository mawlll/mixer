// Manopole, fader, interruttori: legati a un parametro dello stato, con limiti presi dallo schema del server.
// Mouse e dito: trascina in verticale (Maiusc = fine). Tastiera: frecce, Pag, Inizio/Fine, Invio per scrivere, Canc = predefinito.
import { h, valoreTesto, leggiValore, limita, avvisa } from "./dom.js";

/** Descrizione di un parametro seguendo la via nello schema; gli indici di liste e mappe si saltano. */
export function descrizione(schema, via) {
  let d = schema.parametri;
  for (const k of via) d = d.tipo === "oggetto" ? d.campi[k] : d.elemento;
  return d;
}

const LOG_MIN = 1e-3;
export function versoPosizione(v, d) {
  if (d.scala === "log") { const a = Math.max(d.min, LOG_MIN); return Math.log(Math.max(v, a) / a) / Math.log(d.max / a); }
  return (v - d.min) / (d.max - d.min);
}
export function daPosizione(p, d) {
  p = limita(p, 0, 1);
  if (d.scala === "log") { const a = Math.max(d.min, LOG_MIN); return a * (d.max / a) ** p; }
  return d.min + p * (d.max - d.min);
}
/** Arrotonda al passo del parametro, più fitto alle frequenze e ai tempi piccoli. */
export function arrotonda(v, d) {
  let passo = d.passo || 0.01;
  if (d.scala === "log" && passo >= 1) passo = v < 200 ? Math.min(passo, 0.5) : v < 1000 ? 1 : v < 5000 ? 5 : 10;
  return limita(Number((Math.round(v / passo) * passo).toFixed(4)), d.min, d.max);
}

// Corsa del fader come su un banco: 0 dB a tre quarti, tanta corsa dove serve.
const CORSA = [[-60, 0], [-40, 0.13], [-30, 0.23], [-20, 0.36], [-10, 0.54], [-5, 0.645], [0, 0.75]];
export function faderPosizione(db, max) {
  const t = [...CORSA, [max, 1]];
  if (db <= -60) return 0;
  for (let i = 1; i < t.length; i++) if (db <= t[i][0]) return t[i - 1][1] + (t[i][1] - t[i - 1][1]) * (db - t[i - 1][0]) / (t[i][0] - t[i - 1][0]);
  return 1;
}
export function faderDb(p, max) {
  const t = [...CORSA, [max, 1]];
  p = limita(p, 0, 1);
  for (let i = 1; i < t.length; i++) if (p <= t[i][1]) return t[i - 1][0] + (t[i][0] - t[i - 1][0]) * (p - t[i - 1][1]) / (t[i][1] - t[i - 1][1]);
  return max;
}

/**
 * Banco di comandi legati allo stato: `aggiorna()` ridisegna solo quelli il cui valore è cambiato.
 * base(via) -> predefinito da rimettere col doppio clic.
 */
export class Legami {
  #vivi = new Set();
  constructor(stato, schema, base) { this.stato = stato; this.schema = schema; this.base = base; }
  aggiorna() { for (const l of this.#vivi) l(); }
  pulisci() { this.#vivi.clear(); }
  /** Chiama f(valore) adesso e ogni volta che il valore a quella via cambia. */
  segui(via, f) {
    let ultimo = Symbol("mai");
    const passo = () => { const v = this.stato.leggi(via); if (!Object.is(v, ultimo)) { ultimo = v; if (v !== undefined) f(v); } };
    this.#vivi.add(passo);
    passo();
    return () => this.#vivi.delete(passo);
  }
  figlio() { return new Legami(this.stato, this.schema, this.base); }

  /** Casella col valore, scrivibile a mano. */
  casella(via, nome, d = descrizione(this.schema, via), chiave = nome) {
    const i = h("input", { type: "text", class: "valore", "aria-label": `${nome}, valore`, tabindex: -1, inputmode: "text", spellcheck: "false", autocomplete: "off" });
    const mostra = () => { i.value = valoreTesto(this.stato.leggi(via), d); };
    let torna = null, chiusa = true;
    const chiudi = (scrivi) => {
      if (chiusa) return;
      chiusa = true;
      if (scrivi && i.value !== i.dataset.prima) {
        const v = leggiValore(i.value, d);
        if (Number.isNaN(v)) avvisa(`${nome}: non capisco «${i.value}»`, { tipo: "errore", resta: false });
        else if (v < d.min || v > d.max) avvisa(`${nome}: va da ${valoreTesto(d.min, d)} a ${valoreTesto(d.max, d)}`, { tipo: "errore", resta: false });
        else this.stato.imposta(via, v, chiave);
      }
      mostra();
    };
    i.addEventListener("focus", () => { chiusa = false; i.dataset.prima = i.value; torna = i._torna; i._torna = null; i.select(); });
    i.addEventListener("blur", () => chiudi(true));
    i.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); e.stopPropagation(); chiudi(e.key === "Enter"); (torna ?? i).focus(); if (!torna) i.blur(); }
      else e.stopPropagation();
    });
    this.segui(via, () => { if (document.activeElement !== i) mostra(); });
    return i;
  }

  #maniglia(el, via, d, nome, { verso, da, corsa, casella }) {
    let pos = 0;
    const metti = (v) => this.stato.imposta(via, arrotonda(v, d), nome);
    const predefinito = () => { const b = this.base(via); if (b !== undefined) metti(b); };
    el.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault();
      el.focus({ preventScroll: true });
      el.setPointerCapture(e.pointerId);
      pos = verso(this.stato.leggi(via));
      let y = e.clientY, mosso = false;
      const muovi = (m) => {
        const dy = y - m.clientY;
        if (!dy) return;
        if (!mosso) { mosso = true; this.stato.inizia(nome); }
        y = m.clientY;
        pos = limita(pos + dy / corsa() * (m.shiftKey ? 0.1 : 1), 0, 1);
        metti(da(pos));
      };
      const fine = () => { el.removeEventListener("pointermove", muovi); el.removeEventListener("pointerup", fine); el.removeEventListener("pointercancel", fine); if (mosso) this.stato.finisci(); };
      el.addEventListener("pointermove", muovi); el.addEventListener("pointerup", fine); el.addEventListener("pointercancel", fine);
    });
    el.addEventListener("dblclick", predefinito);
    el.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const su = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 }[e.key], v = this.stato.leggi(via);
      if (su) {
        const p = su * (e.shiftKey ? 0.2 : 1);
        let n = d.scala === "log" ? da(verso(v) + p * 0.012) : v + p * (d.unita === "dB" ? 0.5 : Math.max(d.passo, (d.max - d.min) / 100));
        n = arrotonda(n, d);
        if (n === v) n = limita(v + Math.sign(su) * (d.passo || 0.01), d.min, d.max);
        this.stato.imposta(via, arrotonda(n, d), nome);
      } else if (e.key === "Home") metti(d.min);
      else if (e.key === "End") metti(d.max);
      else if (e.key === "Delete" || e.key === "Backspace") predefinito();
      else if (e.key === "Enter" && casella) { casella._torna = el; casella.focus(); }
      else return;
      e.preventDefault();
      e.stopPropagation();
    });
    this.segui(via, (v) => {
      el.style.setProperty("--p", verso(v).toFixed(4));
      el.setAttribute("aria-valuenow", v);
      el.setAttribute("aria-valuetext", valoreTesto(v, d) + (d.unita.startsWith("dB") ? " dB" : ""));
    });
  }

  /** Manopola con nome sopra e valore sotto. `chi` = di quale canale o processore, per la storia e per chi non vede. */
  manopola(via, { nome, chi = "", colore = "", piccola = false } = {}) {
    const d = descrizione(this.schema, via), etichetta = nome ?? d.nome, intero = chi ? `${chi}, ${etichetta.toLowerCase()}` : etichetta;
    const casella = this.casella(via, intero, d);
    const el = h("div", { class: "pomello", role: "slider", tabindex: 0, "aria-label": intero, "aria-valuemin": d.min, "aria-valuemax": d.max, title: `${intero}: doppio clic rimette il predefinito` },
      h("span", { class: "cappuccio" }));
    this.#maniglia(el, via, d, intero, { verso: (v) => versoPosizione(v, d), da: (p) => daPosizione(p, d), corsa: () => 170, casella });
    return h("div", { class: `manopola ${colore} ${piccola ? "piccola" : ""} ${d.min < 0 && d.max > 0 && d.max === -d.min ? "centrata" : ""}` },
      piccola ? null : h("span", { class: "nome", "aria-hidden": "true" }, etichetta), el, casella);
  }

  fader(via, chi) {
    const d = descrizione(this.schema, via), nome = `${chi}, volume`;
    const casella = this.casella(via, nome, d);
    const el = h("div", { class: "fader", role: "slider", tabindex: 0, "aria-orientation": "vertical", "aria-label": nome, "aria-valuemin": d.min, "aria-valuemax": d.max, title: "Doppio clic rimette il predefinito" },
      h("span", { class: "cursore" }));
    this.#maniglia(el, via, d, nome, { verso: (v) => faderPosizione(v, d.max), da: (p) => faderDb(p, d.max), corsa: () => Math.max(60, el.clientHeight - 34), casella });
    const tacche = h("div", { class: "tacche", "aria-hidden": "true" }, [d.max, 0, -10, -20, -40, -60].map((x) =>
      h("span", { stile: { "--p": faderPosizione(x, d.max) } }, x === -60 ? "\u221e" : String(Math.abs(x)))));
    return { el, tacche, casella };
  }

  interruttore(via, testo, { chi = "", classe = "", titolo } = {}) {
    const nome = chi ? `${chi}, ${(titolo ?? testo).toLowerCase()}` : titolo ?? testo;
    const b = h("button", { type: "button", class: `tasto ${classe}`, "aria-label": nome, title: titolo ?? null,
      su: { click: () => this.stato.imposta(via, !this.stato.leggi(via), nome) } }, testo);
    this.segui(via, (v) => b.setAttribute("aria-pressed", String(v)));
    return b;
  }
  scelta(via, voci, chi) {
    const s = h("select", { "aria-label": chi, su: { change: () => this.stato.imposta(via, voci.find(([v]) => String(v) === s.value)[0], chi) } },
      voci.map(([v, t]) => h("option", { value: v }, t)));
    this.segui(via, (v) => { s.value = String(v); });
    return s;
  }
}
