// Forma d'onda con righello, zoom e scorrimento. I picchi arrivano dal server alla risoluzione che serve;
// mentre arrivano si disegnano quelli vecchi, stirati al posto giusto.
import { h, tempo, limita, pulsante } from "./dom.js";
import { leggi } from "./api.js";
import { Tela } from "./tela.js";

export const RIGHELLO = 22;
const PASSI = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];

/**
 * opzioni: via (indirizzo dei picchi, o null), durata, sopra(ctx, onda, colori) disegni in più,
 * giu(t, y, ev) -> {muovi(t, y, ev), fine()} | null: che cosa fa un trascinamento, alto (stile), nome.
 */
export class Onda {
  #vecchi = null; #attesa = 0; #taglia = null; #chiave = "";
  constructor({ via, durata, sopra, giu, nome, minimo = 0.5, tasto, suVista }) {
    Object.assign(this, { via, durata, sopra, giu, minimo, suVista });
    this.da = 0; this.a = durata;
    this.tela = new Tela((c, w, a, k) => this.#disegna(c, w, a, k), { class: "onda", tabindex: 0, role: "group", "aria-label": nome });
    this.el = this.tela.el;
    this.el.addEventListener("pointerdown", (e) => this.#premi(e));
    this.el.addEventListener("wheel", (e) => {
      if (e.ctrlKey || e.metaKey) { e.preventDefault(); this.zoom(2 ** (e.deltaY / 300), this.t(e.offsetX)); }
      else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); this.scorri((e.shiftKey ? e.deltaY || e.deltaX : e.deltaX) / this.tela.w * (this.a - this.da)); }
    }, { passive: false });
    this.el.addEventListener("keydown", (e) => {
      if (tasto?.(e)) { e.preventDefault(); e.stopPropagation(); return; }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "+") this.zoom(0.5); else if (e.key === "-") this.zoom(2);
      else return;
      e.preventDefault(); e.stopPropagation();
    });
  }
  x(t) { return (t - this.da) / (this.a - this.da) * this.tela.w; }
  t(x) { return this.da + x / this.tela.w * (this.a - this.da); }
  comandi() {
    return h("div", { class: "gruppo" }, pulsante("Allontana", () => this.zoom(2), { icona: "meno", solo: true, tipo: "piatto" }),
      pulsante("Avvicina", () => this.zoom(0.5), { icona: "piu", solo: true, tipo: "piatto" }), pulsante("Tutto", () => this.vista(0, this.durata), { tipo: "piatto" }));
  }
  zoom(fattore, centro = this.centro?.() ?? (this.da + this.a) / 2) {
    if (centro < this.da || centro > this.a) centro = (this.da + this.a) / 2;
    const l = limita((this.a - this.da) * fattore, this.minimo, this.durata), da = centro - (centro - this.da) / (this.a - this.da) * l;
    this.vista(da, da + l);
  }
  scorri(ds) { const l = this.a - this.da, da = limita(this.da + ds, 0, this.durata - l); this.vista(da, da + l); }
  vista(da, a) {
    const l = Math.min(this.durata, Math.max(this.minimo, a - da));
    this.da = limita(da, 0, this.durata - l); this.a = this.da + l;
    this.suVista?.(); this.tela.chiedi();
  }
  mostra(via, durata = this.durata) { if (via === this.via && durata === this.durata) return; this.via = via; this.durata = durata; this.#vecchi = null; this.#chiave = ""; if (this.a > durata) this.vista(0, durata); this.tela.chiedi(); }
  chiedi() { this.tela.chiedi(); }

  #premi(e) {
    if (e.button) return;
    const r = this.el.getBoundingClientRect(), dove = (m) => [limita(this.t(m.clientX - r.left), 0, this.durata), m.clientY - r.top];
    const presa = this.giu?.(...dove(e), e);
    if (!presa) return;
    this.el.focus({ preventScroll: true });
    this.el.setPointerCapture(e.pointerId);
    const muovi = (m) => presa.muovi?.(...dove(m), m);
    const fine = (m) => { this.el.removeEventListener("pointermove", muovi); this.el.removeEventListener("pointerup", fine); this.el.removeEventListener("pointercancel", fine); presa.fine?.(m.type === "pointercancel"); };
    this.el.addEventListener("pointermove", muovi); this.el.addEventListener("pointerup", fine); this.el.addEventListener("pointercancel", fine);
  }

  #prendi(w) {
    if (!this.via) return;
    // un po' più largo della vista, su una griglia: scorrere di poco non chiede niente
    const l = this.a - this.da, passo = l / 4, da = Math.max(0, (Math.floor(this.da / passo) - 1) * passo), a = Math.min(this.durata, (Math.ceil(this.a / passo) + 1) * passo);
    const punti = Math.min(8000, Math.round((a - da) / l * w)), chiave = `${this.via}|${da.toFixed(2)}|${a.toFixed(2)}|${punti >> 6}`;
    if (chiave === this.#chiave) return;
    this.#chiave = chiave;
    clearTimeout(this.#attesa);
    this.#attesa = setTimeout(async () => {
      this.#taglia?.abort();
      const { signal } = (this.#taglia = new AbortController());
      try { this.#vecchi = await leggi(`${this.via}?da=${da.toFixed(3)}&a=${a.toFixed(3)}&punti=${punti}`, { segnale: signal }); this.tela.chiedi(); }
      catch (e) { if (e.name !== "AbortError") { this.guasto = e.message; this.tela.chiedi(); } }
    }, this.#vecchi ? 90 : 0);
  }

  #disegna(c, w, a, k) {
    this.#prendi(w);
    const l = this.a - this.da, passo = PASSI.find((p) => p / l * w >= 64) ?? 7200;
    c.strokeStyle = k.griglia; c.fillStyle = k.segno2; c.lineWidth = 1; c.textBaseline = "middle";
    c.beginPath();
    for (let t = Math.ceil(this.da / passo) * passo; t <= this.a; t += passo) {
      const x = Math.round(this.x(t)) + 0.5;
      c.moveTo(x, 0); c.lineTo(x, a);
      c.fillText(tempo(t, passo < 1), x + 4, RIGHELLO / 2);
    }
    c.moveTo(0, RIGHELLO + 0.5); c.lineTo(w, RIGHELLO + 0.5);
    c.stroke();
    const v = this.#vecchi;
    if (v) {
      const n = v.punti, dt = (v.a - v.da) / n, alto = (a - RIGHELLO) / v.canali;
      c.fillStyle = this.colore?.() ?? k.onda; c.globalAlpha = 0.9;
      for (let ch = 0; ch < v.canali; ch++) {
        const mezzo = RIGHELLO + alto * (ch + 0.5), g = alto * 0.47 / 32767, i0 = limita(Math.floor((this.da - v.da) / dt), 0, n), i1 = limita(Math.ceil((this.a - v.da) / dt), 0, n);
        const largo = Math.max(1, dt / l * w);
        c.beginPath();
        for (let i = i0; i < i1; i++) { const su = v.max[ch][i] * g, giu = v.min[ch][i] * g; c.rect(this.x(v.da + i * dt), mezzo - su, largo, Math.max(0.8, su - giu)); }
        c.fill();
      }
      c.globalAlpha = 1;
    } else { c.fillStyle = k.segno2; c.fillText(this.guasto ?? (this.via ? "Carico la forma d'onda" : ""), 12, RIGHELLO + (a - RIGHELLO) / 2); }
    this.sopra?.(c, this, k, w, a);
  }
  butta() { this.tela.butta(); clearTimeout(this.#attesa); this.#taglia?.abort(); }
}
/** Velo sul tratto fuori da `da..a`, con i bordi. */
export function tratto(c, onda, k, w, a, da, fino, colore = k.accento) {
  const x0 = onda.x(da), x1 = onda.x(fino);
  c.fillStyle = k.quadrante; c.globalAlpha = 0.66;
  if (x0 > 0) c.fillRect(0, RIGHELLO, x0, a);
  if (x1 < w) c.fillRect(x1, RIGHELLO, w - x1, a);
  c.globalAlpha = 1; c.fillStyle = colore;
  c.fillRect(x0, 0, x1 - x0, 3);
  c.fillRect(x0 - 0.5, 0, 1, a); c.fillRect(x1 - 0.5, 0, 1, a);
}
export function testina(c, onda, k, a, t) { const x = onda.x(t); c.fillStyle = "#fff"; c.fillRect(x - 0.75, 0, 1.5, a); }
