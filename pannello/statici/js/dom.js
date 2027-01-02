// Attrezzi per costruire la pagina: elementi, icone, finestre, avvisi, numeri all'italiana.
// Niente innerHTML: ogni testo che arriva dal server entra come testo.

/** Crea un elemento: h("button", {class:"b", su:{click:f}, disabled:true}, "Testo", altroNodo). */
export function h(tag, attributi, ...figli) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attributi ?? {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "su") for (const [evento, f] of Object.entries(v)) el.addEventListener(evento, f);
    else if (k === "stile") for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
    else if (k === "dati") Object.assign(el.dataset, v);
    else if (k === "value" || k === "checked" || k === "indeterminate") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  metti(el, figli);
  return el;
}

function metti(el, figli) {
  for (const f of figli) {
    if (f === undefined || f === null || f === false) continue;
    if (Array.isArray(f)) metti(el, f);
    else el.append(f);
  }
}

export function svuota(el, ...figli) { el.replaceChildren(); metti(el, figli); return el; }

const TRATTI = {
  suona: "M5 3.5v11l9-5.5z", ferma: "M4.5 4.5h9v9h-9z", annulla: "M6.5 4 3 7.5 6.5 11M3.5 7.5H11a4 4 0 0 1 0 8H8",
  ripeti: "M11.5 4 15 7.5 11.5 11M14.5 7.5H7a4 4 0 0 0 0 8h3", piu: "M9 3.5v11M3.5 9h11", meno: "M3.5 9h11",
  chiudi: "M4.5 4.5l9 9M13.5 4.5l-9 9", cestino: "M3.5 5h11M7 5V3.5h4V5M5 5l.7 9.5h6.6L13 5M7.8 7.5v4.5M10.2 7.5v4.5",
  indietro: "M11 3.5 5.5 9l5.5 5.5", su: "M3.5 11 9 5.5l5.5 5.5", giu: "M3.5 7 9 12.5 14.5 7", altro: "M4 9h.01M9 9h.01M14 9h.01", cartella: "M2.5 5v9h13V6.5h-7L7 4.5H2.5z",
  file: "M4.5 2.5h6l3 3v10h-9zM10.5 2.5v3h3", scarica: "M9 3v8.5M5.5 8.5 9 12l3.5-3.5M3.5 15h11", carica: "M9 12V3.5M5.5 7 9 3.5 12.5 7M3.5 15h11",
  luna: "M14.5 10.5A6 6 0 1 1 7.5 3.5a5 5 0 0 0 7 7z", sole: "M9 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6M9 2v1.5M9 14.5V16M2 9h1.5M14.5 9H16M4 4l1 1M13 13l1 1M14 4l-1 1M5 13l-1 1",
  stella: "M9 2.8l1.9 4 4.3.5-3.2 3 .9 4.3L9 12.5l-3.9 2.1.9-4.3-3.2-3 4.3-.5z", aiuto: "M6.8 7a2.2 2.2 0 1 1 3.2 2c-.7.4-1 .8-1 1.5M9 13.2h.01M9 2.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13",
  spunta: "M3.5 9.5 7 13l7.5-8", avviso: "M9 3 2.5 14.5h13zM9 7.5v3.5M9 12.8h.01", forbici: "M5 11.5a2 2 0 1 0 .01 0M13 11.5a2 2 0 1 0 .01 0M6 11.8 12.5 3M12 11.8 5.5 3",
  avanti: "M7 3.5 12.5 9 7 14.5", ingranaggio: "M2.5 5.5h7M13.5 5.5h2M11.5 3.5v4M2.5 12.5h2M8.5 12.5h7M6.5 10.5v4", esci: "M7 3H3.5v12H7M8 9h7M12 6l3 3-3 3",
  fader: "M4.5 2.5v13M9 2.5v13M13.500 2.5v13M3 11h3M7.500 6h3M12 9h3", canale: "M2.5 9c2.500 0 2.500-4.500 5-4.500S10 13 12.500 13 14 9 15.500 9",
  onda: "M2.5 9h1.5M6 5.5v7M9 3v12M12 6.5v5M14 9h1.5", ciclo: "M4 11.5A5.5 5.5 0 0 1 9 3.5h3M10 1.5l2 2-2 2M14 6.5A5.5 5.5 0 0 1 9 14.5H6M8 16.5l-2-2 2-2",
};
export function icona(nome) {
  const ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
  s.setAttribute("viewBox", "0 0 18 18"); s.setAttribute("class", "icona"); s.setAttribute("aria-hidden", "true");
  p.setAttribute("d", TRATTI[nome]); s.append(p);
  return s;
}

/** Pulsante. `tipo`: "" | "primo" | "piatto" | "pericolo"; con la sola icona il testo diventa etichetta. */
export function pulsante(testo, azione, { icona: i, tipo = "", solo = false, ...resto } = {}) {
  return h("button", { type: "button", class: `pulsante ${tipo} ${solo ? "solo" : ""}`, "aria-label": solo ? testo : null, title: solo ? testo : null,
    su: { click: azione }, ...resto }, i && icona(i), solo ? null : testo);
}

let contatore = 0;
/** Campo con etichetta: campo("Nome", h("input", …), "aiuto facoltativo"). */
export function campo(nome, controllo, aiuto) {
  const id = controllo.id || (controllo.id = `c${++contatore}`);
  let nota = null;
  if (aiuto) { nota = h("span", { class: "aiuto", id: `${id}a` }, aiuto); controllo.setAttribute("aria-describedby", nota.id); }
  return h("div", { class: "campo" }, h("label", { for: id }, nome), controllo, nota);
}
export function spunta(nome, valore, cambia, altri = {}) {
  return h("label", { class: "spunta" }, h("input", { type: "checkbox", checked: valore, su: { change: (e) => cambia?.(e.target.checked) }, ...altri }), h("span", null, nome));
}
export function scelta(voci, valore, cambia, altri = {}) {
  const s = h("select", { su: { change: () => cambia?.(s.value) }, ...altri }, voci.map(([v, t]) => h("option", { value: v }, t)));
  s.value = valore ?? "";
  return s;
}

// ---------------------------------------------------------------- finestre
/** Finestra modale. azioni: [{testo, valore, tipo, controlla}]; torna il valore dell'azione, o null se chiusa.
 *  `controlla()` falso (anche promessa) = resta aperta. Invio nei campi = azione «primo». */
export function finestra(titolo, corpo, azioni = [{ testo: "Chiudi", valore: null }], { larga = false } = {}) {
  return new Promise((fatto) => {
    const prima = document.activeElement;
    let esito = null, occupata = false;
    const errore = h("p", { class: "errore", role: "alert", hidden: true });
    const premi = async (a) => {
      if (occupata) return;
      errore.hidden = true;
      if (a.controlla) {
        occupata = true;
        try { if (await a.controlla() === false) return; }
        catch (e) { errore.textContent = e.message; errore.hidden = false; return; }
        finally { occupata = false; }
      }
      esito = typeof a.valore === "function" ? a.valore() : a.valore ?? null;
      d.close();
    };
    const primo = azioni.find((a) => a.tipo === "primo" || a.tipo === "pericolo");
    const d = h("dialog", { class: larga ? "finestra larga" : "finestra", "aria-label": titolo },
      h("form", { method: "dialog", su: { submit: (e) => { e.preventDefault(); if (primo) premi(primo); } } },
        h("header", null, h("h2", null, titolo), pulsante("Chiudi", () => d.close(), { icona: "chiudi", solo: true, tipo: "piatto" })),
        h("div", { class: "corpo" }, corpo, errore),
        h("footer", null, azioni.map((a) => a === primo
          ? h("button", { type: "submit", class: `pulsante ${a.tipo}` }, a.testo)
          : pulsante(a.testo, () => premi(a), { tipo: a.tipo ?? "" })))));
    d.addEventListener("close", () => { d.remove(); prima?.isConnected && prima.focus?.(); fatto(esito); });
    document.body.append(d);
    d.showModal();
    (d.querySelector("[autofocus]") ?? d.querySelector(".corpo input, .corpo select, .corpo textarea") ?? d.querySelector("footer button"))?.focus();
  });
}
export const conferma = (titolo, testo, si, tipo = "primo") =>
  finestra(titolo, h("p", null, testo), [{ testo: "Annulla", valore: false }, { testo: si, valore: true, tipo }]);
export async function chiediTesto(titolo, nome, valore = "", si = "Salva") {
  const i = h("input", { type: "text", value: valore, maxlength: 120, autofocus: true });
  queueMicrotask(() => i.select());
  return finestra(titolo, campo(nome, i), [{ testo: "Annulla", valore: null },
    { testo: si, tipo: "primo", valore: () => i.value.trim(), controlla: () => { if (!i.value.trim()) throw new Error("Scrivi un nome"); } }]);
}

/** Avviso breve in basso. azione: {testo, fai}. Gli errori restano finché non si chiudono. */
export function avvisa(testo, { tipo = "", azione = null, resta = tipo === "errore" } = {}) {
  const zona = document.getElementById("avvisi");
  for (const v of zona.children) if (v.dataset.testo === testo) v.remove();
  const via = () => el.remove();
  const el = h("div", { class: `avviso ${tipo}`, dati: { testo } }, h("span", null, testo),
    azione && pulsante(azione.testo, () => { via(); azione.fai(); }, { tipo: "piatto" }),
    pulsante("Chiudi avviso", via, { icona: "chiudi", solo: true, tipo: "piatto" }));
  zona.append(el);
  while (zona.children.length > 4) zona.firstChild.remove();
  if (!resta) setTimeout(via, azione ? 9000 : 4500);
}
export const avvisaErrore = (e) => { if (e?.name !== "AbortError") avvisa(e?.message || "Qualcosa non ha funzionato", { tipo: "errore" }); };
/** Avvolge un'azione: mentre lavora il pulsante è fermo, gli errori si mostrano. */
export const conCura = (f) => async (ev) => {
  const b = ev?.currentTarget;
  if (b?.disabled) return;
  if (b instanceof HTMLButtonElement) b.disabled = true;
  try { await f(ev); } catch (e) { avvisaErrore(e); } finally { if (b instanceof HTMLButtonElement) b.disabled = false; }
};

/** Menu a comparsa sotto un pulsante: voci [{testo, fai, icona, pericolo, spento}] o null (riga). */
export function menu(ancora, voci) {
  document.querySelector(".menu")?.remove();
  const chiudi = (torna = true) => { m.remove(); removeEventListener("pointerdown", fuori, true); removeEventListener("resize", chiudi); if (torna) ancora.focus(); };
  const fuori = (e) => { if (!m.contains(e.target)) chiudi(false); };
  const m = h("div", { class: "menu", role: "menu", su: { keydown: (e) => {
    const b = [...m.querySelectorAll("button:not(:disabled)")], i = b.indexOf(document.activeElement);
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); e.stopPropagation(); chiudi(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); b[(i + (e.key === "ArrowDown" ? 1 : -1) + b.length) % b.length]?.focus(); }
  } } }, voci.map((v) => v ? h("button", { type: "button", role: "menuitem", disabled: v.spento, class: v.pericolo ? "pericolo" : "",
    su: { click: () => { chiudi(); v.fai(); } } }, v.testo) : h("hr")));
  document.body.append(m);
  const r = ancora.getBoundingClientRect(), w = m.offsetWidth, alto = m.offsetHeight;
  m.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
  m.style.top = `${r.bottom + 4 + alto > innerHeight ? Math.max(8, r.top - alto - 4) : r.bottom + 4}px`;
  m.querySelector("button:not(:disabled)")?.focus();
  addEventListener("pointerdown", fuori, true);
  addEventListener("resize", chiudi);
}

// ---------------------------------------------------------------- numeri e tempi
const cifre = (n, d) => n.toLocaleString("it-IT", { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: false });
export const numero = (v, d = 1) => (v === null || v === undefined || !Number.isFinite(v) ? "n.d." : cifre(Object.is(Number(v.toFixed(d)), -0) ? 0 : v, d).replace("-", "\u2212"));
export function valoreTesto(v, d) {
  if (d.unita === "dB" && d.min <= -60 && v <= -60 && d.nome !== "Soglia") return "spento";
  if (d.unita === "Hz") return v >= 1000 ? `${numero(v / 1000, v >= 10000 ? 1 : 2)} kHz` : `${numero(v, v < 100 ? 1 : 0)} Hz`;
  if (d.unita === "dB" || d.unita === "dBTP" || d.unita === "LUFS") return `${v > 0 && d.min < 0 ? "+" : ""}${numero(v, 1)}`;
  if (d.unita === "ms") return v >= 1000 ? `${numero(v / 1000, 2)} s` : `${numero(v, v < 10 ? 1 : 0)} ms`;
  if (d.unita === ":1") return `${numero(v, 1)}:1`;
  if (d.nome === "Posizione") return Math.abs(v) < 0.005 ? "C" : `${v < 0 ? "S" : "D"} ${Math.round(Math.abs(v) * 100)}`;
  if (d.unita === "" && d.max <= 2) return `${Math.round(v * 100)}%`;
  return `${numero(v, d.passo < 0.1 ? 2 : 1)}${d.unita ? " " + d.unita : ""}`;
}
/** Legge quello che si scrive a mano: «-3,5», «2k», «1,2 kHz», «s 30» (posizione), «50%», «spento». NaN se non si capisce. */
export function leggiValore(testo, d) {
  let t = testo.trim().toLowerCase().replace(/\u2212/g, "-").replace(",", ".");
  if (d.unita === "dB" && /^(spento|-inf|-∞)$/.test(t)) return d.min;
  if (d.nome === "Posizione") {
    if (/^c(entro)?$/.test(t)) return 0;
    const n = t.match(/\d+(\.\d+)?/), lato = t.match(/^[sd]|[sd]$/);
    if (n && lato && /^[sd]?\s*\d+(\.\d+)?\s*[sd]?$/.test(t)) return (lato[0] === "s" ? -1 : 1) * Number(n[0]) / 100;
    return Number.NaN;
  }
  const m = t.match(/^([+-]?\d*\.?\d+)\s*(k|khz|hz|db|dbtp|lufs|ms|s|%|:1)?$/);
  if (!m) return Number.NaN;
  let v = Number(m[1]);
  const u = m[2];
  if (u === "k" || u === "khz") v *= 1000;
  if (u === "s" && d.unita === "ms") v *= 1000;
  if (d.unita === "" && d.max <= 2) v /= 100;
  return v;
}
export function tempo(s, decimi = false) {
  if (s === null || s === undefined || !Number.isFinite(s)) return "n.d.";
  const t = decimi ? Math.round(s * 10) / 10 : Math.round(s), o = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, x = t % 60;
  const sec = decimi ? x.toFixed(1).padStart(4, "0").replace(".", ",") : String(x).padStart(2, "0");
  return o ? `${o}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}
/** «1:02:03,5», «2:30», «75» -> secondi; NaN se non si capisce. */
export function leggiTempo(testo) {
  const p = testo.trim().replace(",", ".").split(":");
  if (p.length > 3 || p.some((x) => !/^\d+(\.\d+)?$/.test(x))) return Number.NaN;
  return p.reduce((a, x) => a * 60 + Number(x), 0);
}
export function peso(b) {
  for (const [u, n] of [["TB", 1e12], ["GB", 1e9], ["MB", 1e6], ["kB", 1e3]]) if (b >= n) return `${numero(b / n, b / n < 10 ? 1 : 0)} ${u}`;
  return `${b ?? 0} byte`;
}
export const data = (s) => new Date(s * 1000).toLocaleString("it-IT", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" });
export const quante = (n, uno, tanti) => `${n} ${n === 1 ? uno : tanti}`;
export const limita = (v, a, b) => Math.min(b, Math.max(a, v));
export const coloreDi = (nome) => getComputedStyle(document.documentElement).getPropertyValue(nome).trim();
