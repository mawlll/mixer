// Tela che segue la grandezza dell'elemento e lo schermo, e si ridisegna al massimo una volta per fotogramma.
import { h, coloreDi } from "./dom.js";

let colori = null;
export function inchiostri() {
  return (colori ??= Object.fromEntries(["quadrante", "segno", "segno2", "griglia", "rosso", "blu", "verde", "ocra", "giallo", "accento", "onda"].map((k) => [k, coloreDi(`--${k}`)])));
}
export const cambiaLuce = () => { colori = null; dispatchEvent(new Event("cambia-luce")); };
export const CARATTERE = "'Segoe UI Variable Text', 'Segoe UI', system-ui, sans-serif";
/** Ogni strumento ha un colore, uguale nei canali, nell'onda e nello spettro. */
const TINTE = { cassa: "#f79a3e", rullante: "#f79a3e", panoramici: "#f79a3e", batteria: "#f79a3e", basso: "#a58bff", chitarra: "#5fd08a", tastiera: "#58b4f7", voce: "#ff7d9c", ambiente: "#6fd3da", mix_stereo: "#b9c4d0" };
export const tintaDi = (ruolo) => TINTE[ruolo] ?? "#d9b98c";

export class Tela {
  #chiesto = 0;
  constructor(disegna, attributi = {}) {
    this.el = h("canvas", attributi); this.disegna = disegna; this.w = this.alto = 0;
    this.occhio = new ResizeObserver(() => this.#misura());
    this.occhio.observe(this.el);
    this.luce = () => this.chiedi();
    addEventListener("cambia-luce", this.luce);
  }
  #misura() {
    const r = devicePixelRatio || 1, w = this.el.clientWidth, a = this.el.clientHeight;
    if (!w || !a) return;
    this.w = w; this.alto = a;
    this.el.width = Math.round(w * r); this.el.height = Math.round(a * r);
    this.fai();
  }
  chiedi() { this.#chiesto ||= requestAnimationFrame(() => this.fai()); }
  fai() {
    cancelAnimationFrame(this.#chiesto); this.#chiesto = 0;
    if (!this.w) return;
    const c = this.el.getContext("2d"), r = this.el.width / this.w;
    c.setTransform(r, 0, 0, r, 0, 0);
    c.clearRect(0, 0, this.w, this.alto);
    c.font = `11px ${CARATTERE}`;
    this.disegna(c, this.w, this.alto, inchiostri());
  }
  butta() { this.occhio.disconnect(); removeEventListener("cambia-luce", this.luce); cancelAnimationFrame(this.#chiesto); }
}
