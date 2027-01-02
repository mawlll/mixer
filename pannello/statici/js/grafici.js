// Quadranti del Banco: equalizzatore trascinabile sullo spettro, curva di compressore e gate, lancetta di riduzione.
import { h, limita, valoreTesto, numero } from "./dom.js";
import { Tela } from "./tela.js";
import { filtriDi, rispostaDb } from "./audio/filtri.js";
import { riduzioneStatica } from "./audio/dinamica.js";
import { arrotonda, descrizione } from "./comandi.js";

const F0 = 20, F1 = 20000, OTTAVE = Math.log(F1 / F0);
const DB = 18;
/** Un colore per banda: la stessa maniglia, la stessa collina. */
const BANDE = ["#c77dff", "#58b4f7", "#4bcf98", "#f79a3e", "#ff7d9c", "#6fd3da", "#a5d64c", "#8d9bff"];
export const coloreBanda = (i) => BANDE[i % BANDE.length];
const SENZA = { hpf: null, lpf: null };
const fx = (f, w) => Math.log(f / F0) / OTTAVE * w, xf = (x, w) => F0 * Math.exp(x / w * OTTAVE);
const TIPI = { campana: "Campana", scaffale_basso: "Scaffale basso", scaffale_alto: "Scaffale alto", notch: "Notch" };
export { TIPI as TIPI_EQ };

/** Equalizzatore di un canale. via = ["tracce", id] | ["bus", b] | ["master"]. */
export class GraficoEq {
  constructor({ stato, schema, via, chi, anteprima, scelta, suScelta, tinta }) {
    Object.assign(this, { stato, schema, via, chi, anteprima, suScelta, tinta });
    this.banda = scelta ?? 0;
    this.filtri = this.via[0] === "tracce";
    this.tela = new Tela((c, w, a, k) => this.#disegna(c, w, a, k), { "aria-hidden": "true" });
    this.punti = h("div", { class: "punti" });
    this.el = h("div", { class: "quadrante eq", title: "Doppio clic: aggiungi una banda", su: { dblclick: (e) => this.#aggiungiQui(e) } }, this.tela.el, this.punti);
    this.dati = null;
    this.aggiorna();
  }
  get p() { return this.stato.leggi(this.via); }
  #aggiungiQui(e) {
    if (e.target.closest("button")) return;
    const r = this.el.getBoundingClientRect(), y = (e.clientY - r.top) / r.height;
    this.aggiungi(xf(e.clientX - r.left, r.width), limita((0.5 - y) * 2 * DB, -DB, DB));
  }
  aggiungi(freq = 1000, gain = 0) {
    const eq = this.p.eq, d = descrizione(this.schema, [...this.via, "eq"]);
    if (eq.length >= d.max) return;
    const c = d.elemento.campi;
    this.banda = eq.length;
    this.stato.imposta([...this.via, "eq"], [...eq, { attivo: true, tipo: "campana", freq: arrotonda(freq, c.freq), gain_db: arrotonda(gain, c.gain_db), q: 1, din_db: 0, soglia_db: c.soglia_db.predefinito }], `${this.chi}, nuova banda`);
    this.suScelta(this.banda);
    this.punti.querySelector(`[data-banda="${this.banda}"]`)?.focus();
  }
  togli(i) {
    this.stato.imposta([...this.via, "eq"], this.p.eq.filter((_, k) => k !== i), `${this.chi}, togli banda`);
    this.scegli(Math.max(0, Math.min(i, this.p.eq.length - 1)));
  }
  scegli(i) { this.banda = i; this.aggiorna(); this.suScelta(i); }

  aggiorna() {
    const p = this.p;
    if (!p) return;
    const voci = p.eq.map((b, i) => ({ chiave: String(i), b, i }));
    if (this.filtri) for (const k of ["hpf", "lpf"]) if (p[k].attivo) voci.push({ chiave: k, b: p[k], filtro: k });
    if (voci.map((v) => v.chiave).join() !== [...this.punti.children].map((x) => x.dataset.banda).join()) this.punti.replaceChildren(...voci.map((v) => this.#maniglia(v)));
    voci.forEach((v, n) => {
      const el = this.punti.children[n], g = v.filtro || v.b.tipo === "notch" ? 0 : v.b.gain_db;
      el.style.left = `${(fx(v.b.freq, 1) * 100).toFixed(3)}%`;
      el.style.top = `${(50 - g / DB * 46).toFixed(3)}%`;
      el.classList.toggle("spento", !v.b.attivo);
      el.setAttribute("aria-pressed", String(v.i === this.banda));
      const dove = v.filtro ? (v.filtro === "hpf" ? "Taglia bassi" : "Taglia alti") : `Banda ${v.i + 1}, ${TIPI[v.b.tipo].toLowerCase()}`;
      el.setAttribute("aria-label", `${dove}, ${valoreTesto(v.b.freq, { unita: "Hz" })}${v.filtro || v.b.tipo === "notch" ? "" : `, ${numero(g)} dB, Q ${numero(v.b.q, 2)}`}`);
    });
    this.tela.chiedi();
  }

  #maniglia({ chiave, filtro }) {
    const via = filtro ? [...this.via, filtro] : [...this.via, "eq", Number(chiave)], i = Number(chiave);
    const nome = `${this.chi}, ${filtro ? (filtro === "hpf" ? "taglia bassi" : "taglia alti") : `banda ${i + 1}`}`;
    const df = descrizione(this.schema, [...via, "freq"]), dg = filtro ? null : descrizione(this.schema, [...via, "gain_db"]), dq = filtro ? null : descrizione(this.schema, [...via, "q"]);
    const freq = (f) => this.stato.imposta([...via, "freq"], arrotonda(f, df), nome);
    const el = h("button", { type: "button", class: filtro ? "punto filtro" : "punto", dati: { banda: chiave } }, filtro ? (filtro === "hpf" ? "B" : "A") : String(i + 1));
    const scegli = () => { if (!filtro && this.banda !== i) this.scegli(i); };
    if (!filtro) el.style.setProperty("--tinta", coloreBanda(i));
    el.addEventListener("focus", scegli);
    el.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault(); e.stopPropagation(); el.focus({ preventScroll: true }); el.setPointerCapture(e.pointerId);
      const r = this.el.getBoundingClientRect(), b = this.stato.leggi(via), x0 = e.clientX, y0 = e.clientY, fx0 = fx(b.freq, r.width), g0 = b.gain_db ?? 0, q0 = b.q;
      let mosso = false;
      const muovi = (m) => {
        const dx = m.clientX - x0, dy = m.clientY - y0;
        if (!mosso && Math.hypot(dx, dy) < 2) return;
        if (!mosso) { mosso = true; this.stato.inizia(nome); }
        const fine = m.shiftKey ? 0.2 : 1;
        if (m.altKey && !filtro) { this.stato.imposta([...via, "q"], arrotonda(q0 * 2 ** (-dy / 50), dq), nome); return; }
        freq(xf(fx0 + dx * fine, r.width));
        if (!filtro && this.stato.leggi(via).tipo !== "notch") this.stato.imposta([...via, "gain_db"], arrotonda(g0 - dy * fine / r.height * 2 * DB / 0.92, dg), nome);
      };
      const fine = () => { el.removeEventListener("pointermove", muovi); el.removeEventListener("pointerup", fine); el.removeEventListener("pointercancel", fine); if (mosso) this.stato.finisci(); };
      el.addEventListener("pointermove", muovi); el.addEventListener("pointerup", fine); el.addEventListener("pointercancel", fine);
    });
    el.addEventListener("dblclick", (e) => { e.stopPropagation(); if (!filtro) this.stato.imposta([...via, "gain_db"], 0, nome); });
    if (!filtro) el.addEventListener("wheel", (e) => { e.preventDefault(); this.stato.imposta([...via, "q"], arrotonda(this.stato.leggi(via).q * 2 ** (-e.deltaY / 500), dq), nome); }, { passive: false });
    el.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey) return;
      const b = this.stato.leggi(via), k = e.shiftKey ? 0.25 : 1;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") freq(b.freq * 2 ** ((e.key === "ArrowRight" ? 1 : -1) * k / 12));
      else if (!filtro && (e.key === "ArrowUp" || e.key === "ArrowDown")) this.stato.imposta([...via, "gain_db"], arrotonda(b.gain_db + (e.key === "ArrowUp" ? 0.5 : -0.5) * (e.shiftKey ? 0.2 : 1), dg), nome);
      else if (!filtro && (e.key === "PageUp" || e.key === "PageDown")) this.stato.imposta([...via, "q"], arrotonda(b.q * 2 ** ((e.key === "PageUp" ? 1 : -1) * k / 4), dq), nome);
      else if (e.key === "Delete" || e.key === "Backspace") { if (filtro) this.stato.imposta([...via, "attivo"], false, nome); else this.togli(i); }
      else return;
      e.preventDefault(); e.stopPropagation();
    });
    return el;
  }

  #disegna(c, w, a, k) {
    const y0 = a / 2, y = (db) => y0 - db / DB * a * 0.46;
    c.strokeStyle = k.griglia; c.fillStyle = k.segno2; c.lineWidth = 1; c.textBaseline = "alphabetic";
    c.beginPath();
    for (const f of [30, 40, 50, 60, 70, 80, 90, 200, 300, 400, 500, 600, 700, 800, 900, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000]) { const x = Math.round(fx(f, w)) + 0.5; c.moveTo(x, a - 5); c.lineTo(x, a); }
    for (const f of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) { const x = Math.round(fx(f, w)) + 0.5; c.moveTo(x, 0); c.lineTo(x, a); }
    for (const d of [-12, -6, 6, 12]) { const v = Math.round(y(d)) + 0.5; c.moveTo(0, v); c.lineTo(w, v); }
    c.stroke();
    // spettro vivo
    const sp = this.anteprima.spettro;
    if (this.anteprima.suona && sp) {
      this.dati ??= new Float32Array(sp.frequencyBinCount);
      sp.getFloatFrequencyData(this.dati);
      const passo = 24000 / this.dati.length;
      c.beginPath(); c.moveTo(0, a);
      for (let x = 0; x <= w; x += 2) {
        const da = Math.max(1, Math.floor(xf(x, w) / passo)), fino = Math.max(da + 1, Math.ceil(xf(x + 2, w) / passo));
        let m = -200;
        for (let i = da; i < fino && i < this.dati.length; i++) if (this.dati[i] > m) m = this.dati[i];
        // inclinato di 3 dB per ottava attorno a 1 kHz: la musica così appare in piano
        c.lineTo(x, limita(a * (1 - (m + 3 * Math.log2(xf(x, w) / 1000) + 90) / 84), 0, a));
      }
      c.lineTo(w, a); c.closePath();
      c.globalAlpha = 0.2; c.fillStyle = this.tinta ?? k.segno2; c.fill(); c.globalAlpha = 0.5; c.strokeStyle = this.tinta ?? k.segno2; c.stroke(); c.globalAlpha = 1;
    }
    c.fillStyle = k.segno2;
    for (const [f, t] of [[50, "50"], [100, "100"], [200, "200"], [500, "500"], [1000, "1k"], [2000, "2k"], [5000, "5k"], [10000, "10k"]]) c.fillText(t, fx(f, w) + 3, a - 7);
    for (const d of [-12, -6, 6, 12]) c.fillText(d > 0 ? `+${d}` : String(d).replace("-", "\u2212"), 4, y(d) - 3);
    c.strokeStyle = k.segno2; c.beginPath(); c.moveTo(0, Math.round(y0) + 0.5); c.lineTo(w, Math.round(y0) + 0.5); c.stroke();
    // ogni banda riempie la sua collina, i tagli restano grigi
    const p = this.p, colline = p.eq.map((b, i) => ({ f: filtriDi({ eq: [b], ...SENZA }), colore: coloreBanda(i), scelta: i === this.banda }));
    if (this.filtri) for (const n of ["hpf", "lpf"]) if (p[n].attivo) colline.push({ f: filtriDi({ eq: [], ...SENZA, [n]: p[n] }), colore: k.segno2 });
    for (const q of colline) {
      if (!q.f.length) continue;
      c.beginPath(); c.moveTo(0, y0);
      for (let x = 0; x <= w; x += 2) { const fr = Math.min(xf(x, w), 23000); c.lineTo(x, limita(y(q.f.reduce((s, b) => s + rispostaDb(b, fr), 0)), 0, a)); }
      c.lineTo(w, y0); c.closePath(); c.fillStyle = q.colore; c.globalAlpha = q.scelta ? 0.42 : 0.24; c.fill(); c.globalAlpha = 1;
    }
    // curva totale
    const f = filtriDi(p);
    c.beginPath();
    for (let x = 0; x <= w; x += 2) { const fr = Math.min(xf(x, w), 23000), db = f.reduce((s, b) => s + rispostaDb(b, fr), 0); c.lineTo(x, limita(y(db), -4, a + 4)); }
    c.strokeStyle = k.accento; c.lineWidth = 2; c.lineJoin = "round"; c.stroke();
    // bande che si muovono: tratteggio = fin dove arrivano, linea rossa = dove sono adesso
    const mobili = p.eq.filter((b) => b.attivo && b.din_db && b.tipo !== "notch");
    if (!mobili.length) return;
    const r = this.anteprima.catenaDi?.(this.via[0] === "master" ? "master" : this.via[1])?.riduzioni.eqdin, ora = r?.mosse && performance.now() - r.quando < 200 ? r.mosse : null;
    const linea = (quanto) => { c.beginPath(); for (let x = 0; x <= w; x += 3) { const fr = Math.min(xf(x, w), 23000); c.lineTo(x, limita(y(f.reduce((q, b) => q + rispostaDb(b, fr), 0) + mobili.reduce((q, b, i) => q + mossaDb(b, quanto(b, i), fr), 0)), -4, a + 4)); } c.stroke(); };
    c.strokeStyle = k.rosso; c.lineWidth = 1.5; c.setLineDash([4, 4]); linea((b) => b.din_db); c.setLineDash([]);
    if (ora) linea((b, i) => ora[i] ?? 0);
  }
  butta() { this.tela.butta(); }
}

/** Quanto sposta, a `f`, una banda dinamica che si è mossa di `db` (motore: EqDinamico). */
function mossaDb(b, db, f) {
  const k = 10 ** (db / 20) - 1, t = b.tipo === "campana" ? b.q * (f / b.freq - b.freq / f) : b.tipo === "scaffale_basso" ? f / b.freq : -b.freq / f, d = 1 + t * t;
  return 10 * Math.log10((1 + k / d) ** 2 + (k * t / d) ** 2);
}

/** Curva del compressore (o soglia del gate) con il pallino del livello che arriva, in diretta. */
export class Curva {
  constructor({ leggi, tipo, catena, nome }) {
    this.leggi = leggi; this.tipo = tipo; this.catena = catena;
    this.tela = new Tela((c, w, a, k) => this.#disegna(c, w, a, k), { role: "img", "aria-label": nome });
    this.storia = tipo === "compressore" ? [] : null;             // [livello, riduzione] degli ultimi secondi
    this.el = h("div", { class: `quadrante curva ${this.storia ? "storia" : ""}` }, this.tela.el);
  }
  /** Dietro la curva scorre quello che è successo: livello in grigio, riduzione che scende dall'alto in rosso. */
  passo() {
    const m = this.catena()?.riduzioni[this.tipo], ora = performance.now();
    if (this.storia && m && ora - m.quando < 200 && ora - (this.ultimo ?? 0) > 25) { this.ultimo = ora; this.storia.push([m.livello, m.riduzione]); if (this.storia.length > 240) this.storia.shift(); }
    this.tela.fai();
  }
  #scorri(c, w, a, k) {
    const s = this.storia, dx = w / 239, x0 = w - (s.length - 1) * dx, y = (d) => limita(-d / 60 * a, 0, a);
    c.beginPath(); c.moveTo(x0, a); s.forEach(([l], i) => c.lineTo(x0 + i * dx, y(l))); c.lineTo(w, a); c.closePath();
    c.fillStyle = k.segno2; c.globalAlpha = 0.28; c.fill(); c.globalAlpha = 1;
    c.beginPath(); c.moveTo(x0, 0); s.forEach(([, r], i) => c.lineTo(x0 + i * dx, limita(r / 20 * a, 0, a))); c.lineTo(w, 0);
    c.fillStyle = k.rosso; c.globalAlpha = 0.22; c.fill(); c.globalAlpha = 1;
    c.beginPath(); s.forEach(([, r], i) => c.lineTo(x0 + i * dx, limita(r / 20 * a, 0.75, a))); c.strokeStyle = k.rosso; c.lineWidth = 1.5; c.stroke();
  }
  #disegna(c, w, a, k) {
    if (this.storia) {
      // a sinistra la curva, in un quadrato; a destra il tempo che scorre, con la stessa scala dei livelli
      const q = a + 8;
      if (w > q + 40) {
        c.save(); c.translate(q, 0); c.beginPath(); c.rect(0, 0, w - q, a); c.clip();
        c.strokeStyle = k.griglia; c.lineWidth = 1; c.beginPath();
        for (const d of [-20, -40]) { const y = Math.round(-d / 60 * a) + 0.5; c.moveTo(0, y); c.lineTo(w - q, y); }
        c.moveTo(0.5, 0); c.lineTo(0.5, a); c.stroke();
        if (this.storia.length > 1) this.#scorri(c, w - q, a, k);
        c.fillStyle = k.segno2; c.textBaseline = "alphabetic"; for (const d of [-20, -40]) c.fillText(String(d).replace("-", "\u2212"), 5, -d / 60 * a - 3);
        c.restore();
      }
      w = a;
    }
    const p = this.leggi(), min = this.tipo === "gate" ? -90 : -60, x = (d) => (d - min) / -min * w, y = (d) => a - (d - min) / -min * a;
    if (!p) return;
    c.strokeStyle = k.griglia; c.lineWidth = 1; c.beginPath();
    for (let d = min + (this.tipo === "gate" ? 30 : 20); d < 0; d += this.tipo === "gate" ? 30 : 20) { const u = Math.round(x(d)) + 0.5, v = Math.round(y(d)) + 0.5; c.moveTo(u, 0); c.lineTo(u, a); c.moveTo(0, v); c.lineTo(w, v); }
    c.moveTo(0, a); c.lineTo(w, 0); c.stroke();
    const esce = this.tipo === "gate" ? (d) => (d > p.soglia_db ? d : d - p.riduzione_db)
      : (d) => { const g = 10 ** ((p.trucco_db - riduzioneStatica(p, d)) / 20); return d + 20 * Math.log10(p.mix * g + 1 - p.mix); };
    c.beginPath();
    for (let u = 0; u <= w; u += 1) c.lineTo(u, limita(y(esce(min + u / w * -min)), -3, a + 3));
    c.strokeStyle = p.attivo ? k.accento : k.segno2; c.lineWidth = 2; c.stroke();
    c.setLineDash([3, 3]); c.lineWidth = 1; c.strokeStyle = k.segno; c.beginPath(); c.moveTo(Math.round(x(p.soglia_db)) + 0.5, 0); c.lineTo(Math.round(x(p.soglia_db)) + 0.5, a); c.stroke(); c.setLineDash([]);
    const m = this.catena()?.riduzioni[this.tipo];
    if (p.attivo && m && performance.now() - m.quando < 200 && m.livello > min) {
      const d = Math.min(0, m.livello);
      c.fillStyle = k.segno; c.beginPath(); c.arc(x(d), limita(y(esce(d)), 4, a - 4), 4, 0, 7); c.fill();
    }
  }
  butta() { this.tela.butta(); }
}

/** Riduzione in dB: barra che cala da destra, con numero. `tipo` = nome del processore nella catena. */
export function riduzione(tipo, catena, fondo = 20) {
  const barra = h("span", { class: "gr-barra" }), testo = h("span", { class: "gr-testo" }, "0,0");
  const el = h("div", { class: "gr", title: "Riduzione, in dB" }, h("span", { class: "gr-pista" }, barra), testo);
  let v = 0, scritto = "";
  return { el, passo() {
    const m = catena()?.riduzioni[tipo], ora = m && performance.now() - m.quando < 200 ? m.riduzione : 0;
    v = ora > v ? ora : v + (ora - v) * 0.18;
    if (v < 0.05) v = 0;
    barra.style.setProperty("--p", Math.min(1, v / fondo).toFixed(3));
    const t = numero(v); if (t !== scritto) testo.textContent = scritto = t;
  } };
}
