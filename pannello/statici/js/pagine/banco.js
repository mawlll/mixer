// Il Banco: canali, dettaglio del canale scelto, anteprima dal vivo, versioni.
import { h, svuota, pulsante, finestra, conferma, chiediTesto, conCura, menu, avvisa, avvisaErrore, icona, scelta, campo, tempo, leggiTempo, numero, valoreTesto, limita, quante, data, peso } from "../dom.js";
import { leggi, crea, cambia, togli, schema as prendiSchema, lavori } from "../api.js";
import { Stato, bozze, uguali } from "../stato.js";
import { Legami, faderPosizione, faderDb } from "../comandi.js";
import { GraficoEq, Curva, riduzione, TIPI_EQ } from "../grafici.js";
import { Onda, RIGHELLO, tratto, testina } from "../onda.js";
import { Tela, tintaDi } from "../tela.js";
import { Anteprima, BUS } from "../audio/anteprima.js";
import { automazioneDb } from "../audio/dinamica.js";
import * as lavorazioni from "../lavorazioni.js";
import { COMANDI, esegui, capisci } from "../parole.js";
import { SCORCIATOIE } from "../scorciatoie.js";

const PUNTI = 2000;     // come AUTOMAZIONE_MAX_PUNTI in comune/schema.py

const NOMI_BUS = { voci: "Voci", batteria: "Batteria", strumenti: "Strumenti", master: "Master", riverbero: "Riverbero", eco: "Eco" };
const ORIGINI = { auto: "automatica", manuale: "manuale", copia: "copia" };
// quello che si porta da un canale all'altro: il trattamento, non volume, muto, tempi e instradamento
const COPIABILI = ["hpf", "lpf", "eq", "gate", "compressore", "deesser", "saturazione", "mandate", "larghezza"];
let copiate = null;
// telefono: una parte per volta (le stesse due condizioni stanno in banco.css)
const STRETTO = matchMedia("(max-width: 760px) and (orientation: portrait), (max-height: 599px) and (orientation: landscape)");

export async function apri([id, versioneId]) {
  const [sc, brano0, versioni0] = await Promise.all([prendiSchema(), leggi(`/brani/${id}`), leggi(`/brani/${id}/versioni`)]);
  if (brano0.stato !== "pronto") throw new Error(brano0.stato === "errore" ? brano0.errore ?? "Il brano non è riuscito" : "Il brano è ancora in preparazione: guarda la pagina Lavori");
  let brano = brano0, versioni = versioni0;
  // senza versione nell'indirizzo si va dove ci sono cambi mai salvati, se ce ne sono
  const conBozza = versioneId ? null : versioni.map((v) => [bozze.leggi(v.id)?.quando ?? 0, v]).filter(([q]) => q).sort((x, y) => y[0] - x[0])[0]?.[1];
  const prima = conBozza ?? versioni.find((v) => v.id === versioneId) ?? versioni.find((v) => v.preferita) ?? versioni.at(-1);
  let versione = await leggi(`/versioni/${prima.id}`);
  const sorgenti = await leggi(`/progetti/${brano.progetto_id}/sorgenti`);

  const tracciaDi = (t) => brano.tracce.find((x) => x.id === Number(t));
  const base = (via) => {
    if (via.includes("eq")) return via.at(-1) === "gain_db" ? 0 : via.at(-1) === "q" ? 1 : undefined;
    let o = via[0] === "tracce" ? sc.ruoli[tracciaDi(via[1]).ruolo].predefiniti : sc.predefiniti[via[0]];
    for (const k of via.slice(via[0] === "tracce" ? 2 : 1)) o = o?.[k];
    return o;
  };
  const stato = new Stato(versione.parametri), audio = new Anteprima();
  const fissi = new Legami(stato, sc, base);            // canali
  let legami = fissi.figlio();                          // dettaglio
  let scelto = brano.tracce.find((t) => !stato.leggi(["tracce", t.id]).mute)?.id ?? brano.tracce[0].id;

  // ================================================================ onda, tratto in ciclo, automazione
  const MAX = sc.limiti.anteprima_max_s, D = brano.durata_s;
  let da = D > 40 ? Math.floor(D * 0.3) : 0, a = Math.min(D, da + 30), disegno = false, punto = -1;
  const viaAuto = () => ["tracce", scelto, "automazione"], automazione = () => (tracciaDi(scelto) ? stato.leggi(viaAuto()) : null);
  const ALTO = 12, yDi = (db, alto) => RIGHELLO + 5 + (1 - faderPosizione(db, ALTO)) * (alto - RIGHELLO - 10), dbDi = (y, alto) => Math.round(faderDb(1 - (y - RIGHELLO - 5) / (alto - RIGHELLO - 10), ALTO) * 10) / 10;
  const scriviAuto = (p) => stato.imposta(viaAuto(), p, `${tracciaDi(scelto).nome}, automazione`);
  const onda = new Onda({ via: `/tracce/${brano.tracce[0].id}/picchi`, durata: D, nome: "Forma d'onda: trascina per scegliere il tratto in ciclo, frecce per spostare la testina, I e O per inizio e fine",
    sopra(c, o, k, w, alto) {
      tratto(c, o, k, w, alto, da, a);
      const p = automazione();
      if (p && (p.length || disegno)) {
        c.strokeStyle = k.verde; c.lineWidth = 2; c.beginPath();
        for (let x = 0; x <= w; x += 2) c.lineTo(x, yDi(automazioneDb(p, o.t(x)), alto));
        c.stroke();
        c.fillStyle = k.verde;
        const r = disegno ? 4.5 : 2.5;
        p.forEach((q, i) => { const x = o.x(q.t); if (x > -6 && x < w + 6) { c.beginPath(); c.arc(x, yDi(q.db, alto), i === punto && disegno ? 6.5 : r, 0, 7); c.fill(); } });
        if (disegno && p[punto]) { const t = `${valoreTesto(p[punto].db, { unita: "dB", min: -60, max: 12 })} dB a ${tempo(p[punto].t, true)}`, x = limita(o.x(p[punto].t) + 10, 4, w - c.measureText(t).width - 8); c.fillStyle = k.quadrante; c.fillRect(x - 3, RIGHELLO + 2, c.measureText(t).width + 6, 15); c.fillStyle = k.segno; c.fillText(t, x, RIGHELLO + 10); }
      }
      testina(c, o, k, alto, audio.posizione());
    },
    giu(t, y, ev) { return disegno && y > RIGHELLO && tracciaDi(scelto) ? disegna(t, y, ev) : scegliTratto(t); },
    tasto(e) {
      const k = e.key.toLowerCase(), su = { arrowup: 1, arrowdown: -1 }[k], lato = { arrowright: 1, arrowleft: -1 }[k];
      if (e.ctrlKey || e.metaKey || e.altKey) return false;
      if (disegno) {
        const p = automazione();
        if (!p) return false;
        if (k === "n") { mettiPunto(audio.posizione(), automazioneDb(p, audio.posizione())); return true; }
        if ((lato || su) && punto < 0 && p.length) { punto = 0; onda.chiedi(); return true; }
        if (p[punto]) {
          if (su) { scriviAuto(p.map((q, i) => (i === punto ? { ...q, db: limita(q.db + su * (e.shiftKey ? 0.1 : 0.5), -60, ALTO) } : q))); return true; }
          if (lato && e.shiftKey) { spostaPunto(p, punto, p[punto].t + lato * 0.1, p[punto].db); return true; }
          if (lato) { punto = limita(punto + lato, 0, p.length - 1); onda.chiedi(); return true; }
          if (k === "delete" || k === "backspace") { scriviAuto(p.filter((_, i) => i !== punto)); punto = Math.min(punto, p.length - 2); return true; }
        }
        return false;
      }
      if (lato) audio.vai(limita(audio.posizione() + lato * (e.shiftKey ? 0.1 : 1), da, a - 0.01));
      else if (k === "i") impostaTratto(Math.min(audio.posizione(), a - 1), a); else if (k === "o") impostaTratto(da, Math.max(audio.posizione(), da + 1)); else return false;
      return true;
    } });
  onda.colore = () => (tracciaDi(scelto) ? tintaDi(tracciaDi(scelto).ruolo) : undefined);
  onda.centro = () => limita(audio.posizione(), da, a);
  onda.el.addEventListener("dblclick", (e) => { if (!disegno) return; const i = vicino(e.offsetX, e.offsetY); if (i >= 0) { scriviAuto(automazione().filter((_, k) => k !== i)); punto = -1; } });
  function scegliTratto(t0) {
    const presa = 7 / onda.tela.w * (onda.a - onda.da), bordo = Math.abs(t0 - da) < presa ? "da" : Math.abs(t0 - a) < presa ? "a" : null, era = [da, a];
    let mosso = false;
    return { muovi(t) {
      mosso ||= Math.abs(onda.x(t) - onda.x(t0)) > 3;
      if (!mosso) return;
      let x = bordo === "da" ? a : bordo === "a" ? da : t0;
      const lungo = limita(Math.abs(t - x), 1, MAX);
      if (t < x) { da = Math.max(0, x - lungo); a = x; } else { da = x; a = Math.min(D, x + lungo); }
      mostraTratto(); onda.chiedi();
    }, fine(tolto) { if (tolto) [da, a] = era; else if (!mosso) { audio.vai(t0); if (t0 < da || t0 > a) impostaTratto(t0, t0 + (a - da)); } if (mosso) impostaTratto(da, a); onda.chiedi(); } };
  }
  function impostaTratto(x, y) {
    const l = limita(y - x, 1, Math.min(MAX, D));
    da = limita(x, 0, D - l); a = da + l;
    audio.tratto(da, a); mostraTratto(); onda.chiedi(); stimaScarto();
  }
  const vicino = (x, y) => (automazione() ?? []).findIndex((q) => Math.hypot(onda.x(q.t) - x, yDi(q.db, onda.tela.alto) - y) < 11);
  function mettiPunto(t, db) {
    const p = automazione().filter((q) => Math.abs(q.t - t) > 0.005), n = { t: Math.round(t * 1000) / 1000, db: Math.round(db * 10) / 10 };
    punto = p.findIndex((q) => q.t > n.t); if (punto < 0) punto = p.length;
    if (p.length >= PUNTI) { punto = -1; return avvisa(`al massimo ${PUNTI} punti: togline qualcuno`); }
    scriviAuto([...p.slice(0, punto), n, ...p.slice(punto)]);
  }
  function spostaPunto(p, i, t, db) {
    const lo = i ? p[i - 1].t + 0.01 : 0, hi = i < p.length - 1 ? p[i + 1].t - 0.01 : D;
    scriviAuto(p.map((q, k) => (k === i ? { t: Math.round(limita(t, lo, Math.max(lo, hi)) * 1000) / 1000, db } : q)));
  }
  function disegna(t0, y0) {
    const alto = onda.tela.alto, i = vicino(onda.x(t0), y0), nome = `${tracciaDi(scelto).nome}, automazione`;
    stato.inizia(nome);
    if (i >= 0) { punto = i; onda.chiedi(); return { muovi: (t, y, e) => spostaPunto(automazione(), punto, t, limita(e.shiftKey ? automazione()[punto].db : dbDi(y, alto), -60, ALTO)), fine: () => stato.finisci() }; }
    // a mano libera: un punto ogni pochi pixel, poi si tolgono quelli inutili
    const prima = automazione(), tratti = [{ t: t0, db: dbDi(y0, alto) }];
    let mosso = false;
    return { muovi(t, y) {
      if (Math.abs(onda.x(t) - onda.x(tratti.at(-1).t)) < 4) return;
      mosso = true;
      const u = { t, db: dbDi(y, alto) }, avanti = tratti.length < 2 ? t > t0 : tratti.at(-1).t > tratti[0].t;
      if (avanti ? t > tratti.at(-1).t : t < tratti.at(-1).t) tratti.push(u);
      scriviAuto(unisci(prima, tratti));
    }, fine(tolto) {
      if (tolto) scriviAuto(prima); else if (!mosso) mettiPunto(t0, dbDi(y0, alto)); else { scriviAuto(unisci(prima, semplifica([...tratti].sort((x, y) => x.t - y.t), 0.4))); punto = -1; }
      stato.finisci();
    } };
  }
  function unisci(p, nuovi) {
    const n = [...nuovi].sort((x, y) => x.t - y.t).map((q) => ({ t: Math.round(q.t * 1000) / 1000, db: limita(q.db, -60, ALTO) })).filter((q, i, v) => !i || q.t > v[i - 1].t), lo = n[0].t, hi = n.at(-1).t;
    const tutti = [...p.filter((q) => q.t < lo), ...n, ...p.filter((q) => q.t > hi)];
    let v = tutti;
    for (let tol = 0.2; v.length > PUNTI; tol *= 1.5) v = semplifica(tutti, tol);        // meno fine, mai troncata in fondo
    return v;
  }
  function semplifica(p, tol) {
    if (p.length < 3) return p;
    const u = p[0], v = p.at(-1);
    let peggio = 0, j = 0;
    for (let i = 1; i < p.length - 1; i++) { const d = Math.abs(p[i].db - (u.db + (v.db - u.db) * (p[i].t - u.t) / (v.t - u.t))); if (d > peggio) { peggio = d; j = i; } }
    return peggio <= tol ? [u, v] : [...semplifica(p.slice(0, j + 1), tol).slice(0, -1), ...semplifica(p.slice(j), tol)];
  }

  // ---------------------------------------------------------------- trasporto
  const cDa = h("input", { type: "text", class: "tempo", "aria-label": "Inizio del tratto" }), cA = h("input", { type: "text", class: "tempo", "aria-label": "Fine del tratto" }), ora = h("span", { class: "tempo-ora", role: "timer", "aria-live": "off" });
  for (const c of [cDa, cA]) c.addEventListener("change", () => { const x = leggiTempo(cDa.value), y = leggiTempo(cA.value); if (Number.isNaN(x) || Number.isNaN(y) || y - x < 1 || y - x > MAX || y > D + 0.1) avvisa(`Il tratto va da 1 a ${MAX} secondi, dentro il brano`, { tipo: "errore", resta: false }); else impostaTratto(x, y); mostraTratto(); });
  const mostraTratto = () => { cDa.value = tempo(da, true); cA.value = tempo(a, true); };
  const alterna = conCura(() => { if (audio.suona || audio.vuole) audio.ferma(); else return audio.avvia(); });
  const bSuona = h("button", { type: "button", class: "pulsante primo suona", su: { click: () => alterna() } }), nota = h("span", { class: "stato-ascolto", role: "status" });
  const bDisegna = h("button", { type: "button", class: "pulsante", "aria-pressed": "false", title: "Disegna sull'onda il volume della traccia scelta (tasto D)", su: { click: () => cambiaDisegno() } }, "Disegna il volume");
  function cambiaDisegno(v = !disegno) { disegno = v && !!tracciaDi(scelto); bDisegna.setAttribute("aria-pressed", String(disegno)); bDisegna.classList.toggle("primo", disegno); onda.el.style.cursor = disegno ? "crosshair" : ""; punto = -1; mostraAuto(); onda.chiedi(); }
  const bAuto = pulsante("Togli l'automazione", () => { scriviAuto([]); punto = -1; }, { tipo: "piatto" });
  const mostraAuto = () => { bAuto.hidden = !automazione()?.length; bDisegna.disabled = !tracciaDi(scelto); };
  const volume = h("input", { type: "range", min: -30, max: 6, step: 1, value: 0, "aria-label": "Volume d'ascolto, non tocca il mix", su: { input: () => audio.volumeAscolto(volume.valueAsNumber <= -30 ? 0 : 10 ** (volume.valueAsNumber / 20)) } });
  const tastoSala = (testo, titolo, fai, classe = "solo-t") => { const b = h("button", { type: "button", class: `tasto ${classe}`, "aria-pressed": "false", title: titolo, su: { click: () => { const v = b.getAttribute("aria-pressed") !== "true"; b.setAttribute("aria-pressed", String(v)); fai(v); } } }, testo); return b; };
  const bFinale = tastoSala("Finale", "Ascolta come il file finito: volume e limiter della resa. Spento, senti il mix com'è prima", (v) => { audio.comeIlFile(v); mostraAudio(); }, "acceso"), bMono = tastoSala("Mono", "Ascolta la somma di sinistra e destra, come da un telefono. Non tocca il mix", (v) => audio.inMono(v)), bAttenua = tastoSala("\u221220 dB", "Abbassa l'ascolto di 20 dB. Non tocca il mix", (v) => audio.attenua(v));
  bFinale.setAttribute("aria-pressed", "true");
  function mostraAudio() {
    const attivo = audio.suona || audio.vuole;
    svuota(bSuona, ...pulsante(audio.suona ? "Ferma" : audio.vuole ? "Carico" : "Ascolta", null, { icona: attivo ? "ferma" : "suona" }).childNodes);
    nota.title = audio.carica ? "" : audio.finale ? "Volume finale e limiter sono quelli del file. Il volume si stima sul tratto che suona, finché questa versione non ha una resa" : "Senti il mix prima del volume finale e del limiter";
    nota.classList.toggle("quieta", !audio.carica);
    nota.textContent = audio.carica ? `Carico le tracce: ${audio.caricate} di ${audio.daCaricare}` : audio.finale ? "Come il file finale" : "Senza volume finale e limiter";
    ora.textContent = tempo(audio.posizione(), true);
    if (attivo) gira(); else { disegnaVivi(); }
    onda.chiedi();
  }

  let chiuso = false;
  // ================================================================ misuratori e fotogrammi
  const misuratori = [], vivi = new Set();              // vivi: grafici del dettaglio da ridisegnare mentre suona
  let giro = 0, conta = 0;
  const lufsVivo = h("strong", null, "n.d."), interoVivo = h("span", { title: "Volume percepito da quando hai premuto Ascolta" }, "Intero n.d."), piccoVivo = h("span", null, "Picco n.d.");
  const correla = h("div", { class: "correla", role: "img", title: "Correlazione fra sinistra e destra. Verso +1 il mix regge in mono, sotto lo zero in mono si svuota" }, h("span", null, "\u22121"), h("div", { class: "correla-pista" }, h("span")), h("span", null, "+1"));
  let piccoMax = 0, corr = null, suonava = false;
  const verde = (db) => limita((db + 60) / 66, 0, 1);      // da -60 a +6 dB, lineare
  function disegnaVivi() {
    const v = audio.livelli, adesso = performance.now();
    if (audio.suona && !suonava) piccoMax = 0;
    suonava = audio.suona;
    for (const m of misuratori) {
      for (let c = 0; c < 2; c++) {
        const p = v ? v[m.i * 4 + c] : 0, q = verde(p > 1e-4 ? 20 * Math.log10(p) : -99);
        m.v[c] = q > m.v[c] ? q : Math.max(q, audio.suona ? m.v[c] - 0.012 : 0);
        scriviP(m.barre[c], m.v[c]);
        // il picco resta fermo un secondo e mezzo, poi scende
        if (q >= m.t[c]) { m.t[c] = q; m.da[c] = adesso; } else if (!audio.suona) m.t[c] = 0; else if (adesso - m.da[c] > 1500) m.t[c] = Math.max(q, m.t[c] - 0.01);
        scriviP(m.fermi[c], m.t[c]);
        m.fermi[c].classList.toggle("oltre", m.t[c] > 60 / 66);
      }
      if (m.gr) { const r = audio.catenaDi(m.chi)?.riduzioni.compressore, x = r && adesso - r.quando < 200 ? Math.min(1, r.riduzione / 20) : 0; m.r = x > m.r ? x : m.r + (x - m.r) * 0.18; scriviP(m.gr, m.r < 0.004 ? 0 : m.r); }
    }
    if (ponte.w) ponte.fai();
    if (v) { const x = v[(brano.tracce.length + BUS.length + 1) * 4]; corr = corr === null ? x : corr + (x - corr) * 0.08; } else corr = null;
    if (conta % 6 === 0 || !v) { correla.classList.toggle("vuota", corr === null); correla.classList.toggle("male", corr !== null && corr < 0); correla.style.setProperty("--p", (((corr ?? 1) + 1) / 2).toFixed(3)); correla.setAttribute("aria-label", corr === null ? "Correlazione: non disponibile" : `Correlazione: ${numero(corr)}`); }
    if (v && ++conta % 12 === 0) {
      const n = (brano.tracce.length + BUS.length) * 4;
      interoVivo.textContent = `Intero ${numero(audio.volumeIntero())}`;
      piccoMax = Math.max(piccoMax * 0.97, v[n], v[n + 1]);
      lufsVivo.textContent = numero(audio.volumeBreve());
      piccoVivo.textContent = `Picco ${numero(piccoMax > 1e-4 ? 20 * Math.log10(piccoMax) : null)} dB`;
      piccoVivo.classList.toggle("testo-errore", piccoMax > 1);
    }
    for (const g of vivi) g();
  }
  /** Quanto il brano intero è più forte del tratto in ciclo, dalle forme d'onda e dai fader: il volume finale si regola sul brano, non sul tratto. */
  const sagome = new Map();
  let attesaScarto = 0;
  function stimaScarto() {
    clearTimeout(attesaScarto);
    attesaScarto = setTimeout(async () => {
      const t = brano.tracce.filter((x) => audio.udibile(x.id));
      try {
        await Promise.all(t.map(async (x) => { if (!sagome.has(x.id)) sagome.set(x.id, await leggi(`/tracce/${x.id}/picchi?punti=2000`)); }));
      } catch { return; }             // senza sagome si stima sul tratto e basta
      if (chiuso) return;
      const n = 2000, e = new Float64Array(n);
      for (const x of t) { const o = sagome.get(x.id), g = 10 ** (stato.leggi(["tracce", x.id, "gain_db"]) / 10), m = o.max[0].length; for (let i = 0; i < n; i++) { const k = Math.min(m - 1, Math.floor(i / n * D / o.durata_s * m)); if (i / n * D < o.durata_s) for (let c = 0; c < o.max.length; c++) e[i] += g / o.max.length * (o.max[c][k] - o.min[c][k]) ** 2; } }
      const media = (v) => v.reduce((q, y) => q + y, 0) / (v.length || 1), forza = (v) => { const s = media(v) / 10; return media(v.filter((y) => y >= s)); };
      const tutto = forza(e), pezzo = forza(e.slice(Math.floor(da / D * n), Math.max(Math.floor(da / D * n) + 1, Math.ceil(a / D * n))));
      audio.volumeFinale.scarto = tutto > 0 && pezzo > 0 ? limita(10 * Math.log10(tutto / pezzo), -6, 30) : 0;
    }, 400);
  }
  /** L'ultima resa di questa versione sa il guadagno esatto (finché non si tocca niente) e la curva di «abbina». */
  function usaResa() {
    const r = versioni.find((v) => v.id === versione.id)?.rese?.filter((x) => typeof x.misure?.guadagno_db === "number").sort((x, y) => x.creato - y.creato).at(-1);
    // le rese fatte prima della 1.4 non hanno la curva: il loro guadagno da solo darebbe un volume sbagliato, meglio la stima
    const intero = r && (r.misure.abbina || !stato.leggi(["master", "abbina", "attivo"]));
    audio.resaNota(r && { guadagno_db: stato.sporco || !intero ? null : r.misure.guadagno_db, abbina: r.misure.abbina });
  }
  function gira() {
    cancelAnimationFrame(giro);
    giro = requestAnimationFrame(() => { ora.textContent = tempo(audio.posizione(), true); onda.tela.chiedi(); disegnaVivi(); if (audio.suona || audio.vuole) gira(); });
  }

  const scriviP = (el, x) => { const t = x.toFixed(3); if (el._p !== t) el.style.setProperty("--p", el._p = t); };
  /** Tutti i canali in una riga, per gli schermi dove le strisce non ci stanno: barra = livello, riga bianca = fader. Un tocco porta al canale. */
  const ponte = new Tela((c, w, alto, k) => {
    const o = ordine(), l = w / o.length;
    o.forEach((chi, i) => {
      const x = i * l, b = Math.min(14, l - 8), xb = x + (l - b) / 2, m = misuratori.find((q) => q.chi === chi), p = m ? Math.max(...m.v) : 0;
      if (chi === scelto) { c.fillStyle = k.griglia; c.fillRect(x, 0, l, alto); c.fillStyle = k.accento; c.fillRect(x + 2, alto - 3, l - 4, 3); }
      const su = 4, giu = alto - 7, h0 = giu - su;
      c.fillStyle = k.griglia; c.fillRect(xb, su, b, h0);
      for (const [da, a, col] of [[0, 42 / 66, k.accento], [42 / 66, 60 / 66, k.giallo], [60 / 66, 1, k.rosso]]) if (p > da) { const q = Math.min(p, a); c.fillStyle = col; c.fillRect(xb, giu - q * h0, b, (q - da) * h0); }
      const t = tracciaDi(chi), via = t ? ["tracce", t.id, "gain_db"] : BUS.includes(chi) ? ["bus", chi, "gain_db"] : chi === "master" ? null : [chi, "livello_db"];
      if (via) { const y = giu - faderPosizione(stato.leggi(via) ?? 0, 12) * h0; c.fillStyle = t && !audio.udibile(t.id) ? k.segno2 : k.segno; c.fillRect(x + 3, Math.round(y) - 1, l - 6, 2); }
    });
  }, { class: "ponte", "aria-hidden": "true" });
  ponte.el.addEventListener("click", (e) => { const o = ordine(); scegli(o[limita(Math.floor(e.offsetX / ponte.w * o.length), 0, o.length - 1)]); });

  // ================================================================ canali
  const canali = h("div", { class: "canali", role: "group", "aria-label": "Canali", su: { click: (e) => {
    // il fondo della striscia vale come il nome; i comandi restano comandi
    if (e.target.closest("button, input, select, [role=slider]")) return;
    const c = e.target.closest(".canale")?.dataset.chi, chi = Number(c) || c;
    if (chi && chi !== scelto) scegli(chi, false);
  } } });
  const SPIE = [["F", "filtri", (t) => t.hpf?.attivo || t.lpf?.attivo], ["G", "gate", (t) => t.gate?.attivo], ["E", "equalizzatore", (t) => t.eq.some((b) => b.attivo)], ["C", "compressore", (t) => t.compressore.attivo || t.deesser?.attivo], ["S", "saturazione", (t) => t.saturazione.attivo]];
  const spie = (via, quali = SPIE) => {
    const el = h("div", { class: "spie" }, quali.map(([l, n]) => h("span", { title: n }, l)));
    fissi.segui(via, (t) => { quali.forEach(([, , f], i) => el.children[i].classList.toggle("su", !!f(t))); el.setAttribute("aria-label", `Accesi: ${quali.filter(([, , f]) => f(t)).map(([, n]) => n).join(", ") || "niente"}`); el.setAttribute("role", "img"); });
    return el;
  };
  const livello = (i, chi) => {
    const barre = [h("span"), h("span")], fermi = [h("i"), h("i")], gr = h("span");
    misuratori.push({ i, chi, barre, fermi, gr, v: [0, 0], t: [0, 0], da: [0, 0], r: 0 });
    return h("div", { class: "livelli", "aria-hidden": "true" }, barre.map((b, c) => h("div", { class: "livello" }, b, fermi[c])), h("div", { class: "gr-striscia", title: "Quanto sta togliendo il compressore" }, gr));
  };
  const corsa = (f, m) => h("div", { class: "corsa" }, f.tacche, f.el, m ?? h("span"));
  const nomeCanale = (chi, testo) => h("button", { type: "button", class: "nome-canale", title: `Apri ${testo}`, su: { click: () => { scegli(chi); mostraVista("canale"); } } }, h("span", null, testo.replace(/ \(da .*\)$/, "")));
  function costruisciCanali() {
    const dove = canali.scrollLeft;
    fissi.pulisci(); misuratori.length = 0;
    const n = brano.tracce.length;
    svuota(canali, brano.tracce.map((t, i) => {
      const via = ["tracce", t.id], f = fissi.fader([...via, "gain_db"], t.nome);
      return h("div", { class: "canale", stile: { "--tinta": tintaDi(t.ruolo) }, dati: { chi: t.id }, role: "group", "aria-label": t.nome }, spie(via), fissi.manopola([...via, "pan"], { chi: t.nome, piccola: true }),
        h("div", { class: "tasti" }, fissi.interruttore([...via, "mute"], "M", { chi: t.nome, titolo: "Muto", classe: "muto" }), fissi.interruttore([...via, "solo"], "S", { chi: t.nome, titolo: "Solo", classe: "solo-t" }), fissi.interruttore([...via, "inverti_fase"], "Ø", { chi: t.nome, titolo: "Inverti fase", classe: "fase" })),
        corsa(f, livello(i, t.id)), f.casella, nomeCanale(t.id, t.nome));
    }), BUS.map((b, i) => {
      const f = fissi.fader(["bus", b, "gain_db"], `Bus ${NOMI_BUS[b].toLowerCase()}`);
      return h("div", { class: `canale gruppo-b ${i ? "" : "primo-b"}`, dati: { chi: b }, role: "group", "aria-label": `Bus ${NOMI_BUS[b].toLowerCase()}` }, spie(["bus", b], SPIE.slice(2)), h("span"),
        h("div", { class: "tasti" }, fissi.interruttore(["bus", b, "mute"], "M", { chi: `Bus ${NOMI_BUS[b].toLowerCase()}`, titolo: "Muto: zittisce tutte le tracce del gruppo", classe: "muto" }), fissi.interruttore(["bus", b, "solo"], "S", { chi: `Bus ${NOMI_BUS[b].toLowerCase()}`, titolo: "Solo: si sentono le tracce del gruppo", classe: "solo-t" })), corsa(f, livello(n + i, b)), f.casella, nomeCanale(b, NOMI_BUS[b]));
    }), ["riverbero", "eco"].map((b) => {
      const f = fissi.fader([b, "livello_db"], NOMI_BUS[b]);
      return h("div", { class: "canale gruppo-b", dati: { chi: b }, role: "group", "aria-label": NOMI_BUS[b] }, h("span"), h("span"), h("div", { class: "tasti" }, acceso([b, "attivo"], NOMI_BUS[b], fissi)), corsa(f), f.casella, nomeCanale(b, NOMI_BUS[b]));
    }), h("div", { class: "canale gruppo-b master", dati: { chi: "master" }, role: "group", "aria-label": "Master" }, spie(["master"], SPIE.slice(2)), h("div", { class: "uscita", title: "Volume percepito degli ultimi 3 secondi" }, lufsVivo, h("span", null, "LUFS, 3 s"), interoVivo, piccoVivo),
      h("div", { class: "corsa" }, h("div", { class: "tacche", "aria-hidden": "true" }, [0, -12, -24, -40].map((x) => h("span", { stile: { "--p": (x + 60) / 66 } }, String(Math.abs(x))))), livello(n + BUS.length, "master")), correla, nomeCanale("master", "Master")));
    canali.scrollLeft = dove;
    segnaScelto(); zitti();
  }
  function zitti() { for (const t of brano.tracce) { audio.p = stato.radice; canali.querySelector(`[data-chi="${t.id}"]`)?.classList.toggle("zitto", !audio.udibile(t.id)); } for (const b of BUS) canali.querySelector(`[data-chi="${b}"]`)?.classList.toggle("zitto", !!stato.leggi(["bus", b]).mute); }
  const segnaScelto = () => { for (const c of canali.children) c.classList.toggle("scelto", c.dataset.chi === String(scelto)); };
  function scegli(chi, porta = true) {
    if (chi !== scelto) stato.finisci();
    scelto = chi; punto = -1; bandaScelta = 0;
    segnaScelto();
    if (porta) canali.querySelector(`[data-chi="${chi}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (tracciaDi(chi)) onda.mostra(`/tracce/${chi}/picchi`); else if (disegno) cambiaDisegno(false);
    audio.guarda(chi); costruisciDettaglio(); mostraAuto(); onda.chiedi();
  }

  // ================================================================ dettaglio
  const dettaglio = h("section", { class: "dettaglio", "aria-label": "Canale scelto" });
  let bandaScelta = 0, daButtare = [];
  const stretto = STRETTO, aperta = { canale: stretto.matches ? "eq" : "dinamica", master: "uscita" }, genere = () => (scelto === "master" ? "master" : "canale");
  stretto.addEventListener("change", mostraScheda);
  function acceso(via, chi, l = legami) {
    const b = h("button", { type: "button", class: "tasto acceso", su: { click: () => stato.imposta(via, !stato.leggi(via), `${chi}, acceso`) } });
    l.segui(via, (v) => { b.textContent = v ? "Sì" : "No"; b.setAttribute("aria-pressed", String(v)); b.setAttribute("aria-label", `${chi}: ${v ? "acceso" : "spento"}`); });
    return b;
  }
  /** Processore con interruttore, comandi e, se serve, scelte nella testata. */
  function modulo(titolo, via, chi, colore, campi, { testa, davanti, largo, gr, parte = "dinamica" } = {}) {
    const nome = `${chi}, ${titolo.toLowerCase()}`, misura = gr && riduzione(gr, () => audio.catenaDi(scelto));
    if (misura) vivi.add(misura.passo);
    const el = h("section", { class: `modulo-fx ${largo ? "largo" : ""}`, dati: { parte } }, h("header", null, acceso([...via, "attivo"], nome), h("h3", null, titolo), testa, misura?.el),
      h("div", { class: "comandi" }, davanti, campi.map(([k, n]) => legami.manopola([...via, k], { nome: n, chi: nome, colore }))));
    legami.segui([...via, "attivo"], (v) => el.classList.toggle("spento", !v));
    return el;
  }
  const curva = (via, tipo, nome) => { const c = new Curva({ leggi: () => stato.leggi(via), tipo, catena: () => audio.catenaDi(scelto), nome }); vivi.add(() => c.passo()); legami.segui(via, () => c.tela.chiedi()); daButtare.push(c); return c.el; };
  const tipoSat = (via, chi) => legami.scelta([...via, "tipo"], [["nastro", "Nastro"], ["valvola", "Valvola"], ["morbida", "Morbida"]], `${chi}, tipo di saturazione`);
  /** Chi comanda il compressore: il canale stesso o un'altra traccia (la cassa che fa posto nel basso). */
  function comando(via, chi) {
    if (via[0] === "master") return null;
    const v = [...via, "compressore", "comando_id"], altre = brano.tracce.filter((t) => t.id !== scelto);
    const s = h("select", { "aria-label": `${chi}, chi comanda il compressore`, title: "Il compressore ascolta questa traccia, com'è registrata, anche se è muta", su: { change: () => stato.imposta(v, s.value ? Number(s.value) : null, `${chi}, comando del compressore`) } },
      h("option", { value: "" }, "Comandato da sé"), altre.map((t) => h("option", { value: t.id }, `Da ${t.nome}`)));
    legami.segui(v, (x) => { s.value = x ?? ""; });
    return s;
  }
  const compressore = (via, chi) => modulo("Compressore", [...via, "compressore"], chi, "rosso", [["soglia_db"], ["rapporto"], ["attacco_ms"], ["rilascio_ms"], ["ginocchio_db"], ["trucco_db"], ["mix"], ["ascolta_da_hz"]], { davanti: curva([...via, "compressore"], "compressore", "Curva del compressore"), testa: comando(via, chi), largo: true, gr: "compressore" });
  const saturazione = (via, chi) => modulo("Saturazione", [...via, "saturazione"], chi, "ocra", [["drive_db"], ["mix"]], { testa: tipoSat([...via, "saturazione"], chi) });

  function equalizzatore(via, chi) {
    const banda = h("div", { class: "banda" }), numeri = h("div", { class: "gruppo" });
    let interni = legami.figlio();
    const di = (classe, m) => { m.classList.add(classe); return m; };
    // schermi bassi: le manopole del movimento prendono il posto delle altre
    const bMossa = h("button", { type: "button", class: "tasto acceso scambia", "aria-pressed": "false", title: "Mostra le manopole della banda che si muove da sola quando il suono passa la soglia", su: { click: () => { const v = sezione.toggleAttribute("data-mossa"); bMossa.setAttribute("aria-pressed", String(v)); } } }, "Si muove");
    const g = new GraficoEq({ stato, schema: sc, via, chi, anteprima: audio, scelta: bandaScelta, tinta: tracciaDi(scelto) && tintaDi(tracciaDi(scelto).ruolo), suScelta: (i) => { bandaScelta = i; mostraBanda(); } });
    daButtare.push(g);
    let forma = "";
    function mostraBanda() {
      const eq = stato.leggi([...via, "eq"]);
      if (g.banda >= eq.length) g.banda = Math.max(0, eq.length - 1);
      const b = eq[g.banda], v = [...via, "eq", g.banda], nome = `${chi}, banda ${g.banda + 1}`, notch = b?.tipo === "notch";
      forma = `${eq.length}/${g.banda}/${notch}`;
      svuota(numeri, eq.map((_, i) => h("button", { type: "button", class: "tasto", "aria-pressed": String(i === g.banda), "aria-label": `Banda ${i + 1}`, su: { click: () => g.scegli(i) } }, String(i + 1))),
        pulsante("Aggiungi una banda", () => g.aggiungi(), { icona: "piu", solo: true, tipo: "piatto", disabled: eq.length >= 8 }));
      interni.pulisci();
      bMossa.hidden = !b || notch;
      svuota(banda, b ? [acceso([...v, "attivo"], nome, interni), interni.scelta([...v, "tipo"], Object.entries(TIPI_EQ), `${nome}, tipo`), di("ferma", interni.manopola([...v, "freq"], { chi: nome, colore: "blu" })), !notch && di("ferma", interni.manopola([...v, "gain_db"], { chi: nome, colore: "blu" })),
        di("ferma", interni.manopola([...v, "q"], { chi: nome, colore: "blu" })), !notch && di("mossa", interni.manopola([...v, "din_db"], { nome: "Si muove", chi: nome, colore: "rosso" })), !notch && di("mossa", interni.manopola([...v, "soglia_db"], { chi: nome, colore: "rosso" })), pulsante("Togli", () => g.togli(g.banda), { tipo: "piatto" })] : h("p", { class: "piccolo" }, "Nessuna banda. Il tasto più ne aggiunge una, o due tocchi sul grafico dove serve."));
    }
    mostraBanda();
    legami.segui(via, () => { const eq = stato.leggi([...via, "eq"]); if (g.banda >= eq.length && eq.length) g.banda = eq.length - 1; g.aggiorna(); if (forma !== `${eq.length}/${g.banda}/${eq[g.banda]?.tipo === "notch"}`) mostraBanda(); else interni.aggiorna(); });
    let n = 0;
    vivi.add(() => { if (n++ % 2 === 0) g.tela.fai(); });
    const sezione = h("section", { class: "modulo-eq", dati: { parte: "eq" } }, h("header", null, h("h3", null, "Equalizzatore"), numeri, bMossa), g.el, banda);
    return sezione;
  }

  function costruisciDettaglio() {
    for (const g of daButtare) g.butta();
    daButtare = []; vivi.clear(); legami.pulisci();
    const t = tracciaDi(scelto), b = BUS.includes(scelto);
    if (scelto === "parole") return paginaParole();
    const nome = t?.nome ?? (b ? `Bus ${NOMI_BUS[scelto].toLowerCase()}` : NOMI_BUS[scelto]), via = t ? ["tracce", t.id] : b ? ["bus", scelto] : [scelto];
    const incolla = pulsante("Incolla", () => incollaQui(), { disabled: !copiate });
    const note = () => [t?.dettagli && h("span", { class: "piccolo misure-canale" }, `${numero(t.dettagli.lufs)} LUFS, picco ${numero(t.dettagli.picco_db)} dB`, t.dettagli.sottrazione && `. ${t.dettagli.sottrazione.testo}`, notaSeparazione(t) && `. ${notaSeparazione(t)}`),
      t && notaAllineamento(t) && h("span", { class: "piccolo allineata", title: notaAllineamento(t) }, notaAllineamento(t))];
    const passa = (d, nome, i) => { const o = ordine(), n = o[o.indexOf(scelto) + d]; const b = pulsante(nome, () => scegli(n), { icona: i, solo: true, tipo: "piatto", disabled: n === undefined }); b.classList.add("solo-stretto"); return b; };
    const testa = h("header", null, passa(-1, "Canale prima", "indietro"), h("h2", t ? { stile: { "--tinta": tintaDi(t.ruolo) } } : null, h("span", { title: nome }, nome)), passa(1, "Canale dopo", "avanti"),
      t && scelta(Object.entries(sc.ruoli).map(([k, r]) => [k, r.nome]), t.ruolo, conCura(async () => { const s = testa.querySelector("select"); await cambia(`/tracce/${t.id}`, { ruolo: s.value }); t.ruolo = s.value; canali.querySelector(`[data-chi="${t.id}"]`)?.style.setProperty("--tinta", tintaDi(t.ruolo)); onda.chiedi(); costruisciDettaglio(); }), { "aria-label": `${nome}, ruolo` }),
      (t || b || scelto === "master") && [pulsante("Copia", () => copiaDaQui(), { title: "Copia il trattamento di questo canale (tasto C)" }), incolla],
      pulsante("Ripristina", () => ripristina(), { title: "Rimette i valori di partenza del canale" }),
      t && pulsante("Lavorazioni", (e) => menuTraccia(e.currentTarget, t)),
      altroCanale(t, () => testa.querySelector("select")), note());
    for (const x of testa.children) if (!x.matches("h2, .solo-stretto")) x.classList.add("solo-largo");
    if (scelto === "riverbero") return svuota(dettaglio, testa, h("div", { class: "comandi modulo-fx" }, h("div", { class: "comandi" }, acceso(["riverbero", "attivo"], nome), legami.scelta(["riverbero", "tipo"], [["stanza", "Stanza"], ["sala", "Sala"], ["piastra", "Piastra"]], "Riverbero, tipo"),
      ["decadimento_s", "predelay_ms", "smorzamento_hz", "hpf_hz", "livello_db"].map((k) => legami.manopola([scelto, k], { chi: nome, colore: "verde", nome: { predelay_ms: "Attesa", smorzamento_hz: "Smorza" }[k] })))), mandateDi("riverbero_db", "riverbero"));
    if (scelto === "eco") return svuota(dettaglio, testa, h("div", { class: "comandi modulo-fx" }, h("div", { class: "comandi" }, acceso(["eco", "attivo"], nome), legami.interruttore(["eco", "pingpong"], "Destra e sinistra", { chi: nome }),
      ["tempo_ms", "ripetizioni", "lpf_hz", "livello_db"].map((k) => legami.manopola([scelto, k], { chi: nome, colore: "verde" })))), mandateDi("eco_db", "eco"));
    const destra = h("div", { class: "colonna" });
    if (t) destra.append(compressore(via, nome),
      h("section", { class: "modulo-fx", dati: { parte: "ingresso" } }, h("header", null, h("h3", null, "Ingresso"), legami.scelta([...via, "bus"], ["voci", "batteria", "strumenti", "master"].map((x) => [x, `Verso ${NOMI_BUS[x].toLowerCase()}`]), `${nome}, uscita`)),
        h("div", { class: "comandi" }, legami.manopola([...via, "ritardo_ms"], { chi: nome }), t.canali > 1 && legami.manopola([...via, "larghezza"], { chi: nome }), h("div", { class: "con-nome" }, h("span", { class: "nome", "aria-hidden": "true" }, "Fase"), legami.interruttore([...via, "inverti_fase"], "Ø", { chi: nome, titolo: "Inverti fase", classe: "acceso" })))),
      ...[["hpf", "Taglia bassi"], ["lpf", "Taglia alti"]].map(([k, n]) => modulo(n, [...via, k], nome, "blu", [["freq"]], { testa: legami.scelta([...via, k, "pendenza"], [[12, "12 dB"], [24, "24 dB"]], `${nome}, ${n.toLowerCase()}, pendenza`), parte: "ingresso" })),
      h("section", { class: "modulo-fx", dati: { parte: "mandate" } }, h("header", null, h("h3", null, "Mandate")), h("div", { class: "comandi" }, legami.manopola([...via, "mandate", "riverbero_db"], { chi: nome, colore: "verde" }), legami.manopola([...via, "mandate", "eco_db"], { chi: nome, colore: "verde" }))),
      modulo("Gate", [...via, "gate"], nome, "rosso", [["soglia_db"], ["riduzione_db"], ["attacco_ms"], ["tenuta_ms"], ["rilascio_ms"]], { gr: "gate", parte: "ingresso" }),
      h("div", { class: "note-canale", dati: { parte: "ingresso" } }, note()),
      modulo("De-esser", [...via, "deesser"], nome, "rosso", [["freq"], ["soglia_db"], ["max_db", "Massimo"]], { gr: "deesser" }), saturazione(via, nome));
    else {
      destra.append(compressore(via, nome), saturazione(via, nome));
      if (scelto === "master") destra.append(...moduliMaster(nome));
    }
    const parti = [t && ["ingresso", "Ingresso", (o) => o.hpf.attivo || o.lpf.attivo || o.gate.attivo], ["eq", "EQ", (o) => o.eq.some((x) => x.attivo)], ["dinamica", "Dinamica", (o) => o.compressore.attivo || o.deesser?.attivo || o.saturazione.attivo],
      t && ["mandate", "Mandate", (o) => o.mandate.riverbero_db > -60 || o.mandate.eco_db > -60], scelto === "master" && ["uscita", "Uscita", (o) => o.limiter.attivo || o.abbina.attivo || o.lufs !== null]].filter(Boolean);
    const schede = h("div", { class: "schede", role: "group", "aria-label": "Parti del canale, nell'ordine del segnale" }, parti.map(([k, n, f]) => {
      const b = h("button", { type: "button", class: "scheda", dati: { scheda: k }, su: { click: () => { aperta[genere()] = k; mostraScheda(); } } }, h("span", { class: "spia", "aria-hidden": "true" }), n);
      legami.segui(via, (o) => { const su = !!f(o); b.classList.toggle("accesa", su); b.setAttribute("aria-label", `${n}, ${su ? "acceso" : "spento"}`); });
      return b;
    }));
    svuota(dettaglio, testa, schede, h("div", { class: "moduli" }, equalizzatore(via, nome), destra));
    mostraScheda();
    dettaglio.scrollTop = 0;
  }
  /** Su schermo largo l'equalizzatore sta sempre a sinistra e le schede cambiano la colonna destra; su telefono c'è una parte per volta. */
  function mostraScheda() {
    const ci = [...dettaglio.querySelectorAll(".scheda")].map((b) => b.dataset.scheda);
    let s = aperta[genere()];
    if (!ci.includes(s)) s = "dinamica";
    if (s === "eq" && !stretto.matches) s = "dinamica";
    dettaglio.dataset.scheda = s;
    for (const b of dettaglio.querySelectorAll(".scheda")) b.setAttribute("aria-pressed", String(b.dataset.scheda === s));
    dettaglio.querySelector(".moduli")?.scrollTo(0, 0);
  }
  function mostraVista(v) { el.dataset.vista = v; for (const b of viste.children) b.setAttribute("aria-pressed", String(b.dataset.vista === v)); }
  const viste = h("nav", { class: "viste", "aria-label": "Parti del Banco" }, [["fader", "Fader", "fader"], ["canale", "Canale", "canale"], ["onda", "Onda", "onda"]].map(([k, n, i]) => h("button", { type: "button", dati: { vista: k }, su: { click: () => mostraVista(k) } }, icona(i), n)));
  /** Su telefono le azioni del canale stanno in un menu. */
  function altroCanale(t, ruolo) {
    const b = pulsante("Azioni del canale", (e) => { const qui = e.currentTarget, tratta = !!stato.leggi(viaScelto())?.eq; menu(qui, [
      tratta && { testo: "Copia il trattamento", fai: copiaDaQui }, tratta && { testo: "Incolla il trattamento", spento: !copiate, fai: incollaQui }, { testo: "Ripristina i valori di partenza", fai: ripristina },
      t && { testo: "Cambia strumento", fai: conCura(async () => { const s = scelta(Object.entries(sc.ruoli).map(([k, r]) => [k, r.nome]), t.ruolo, null, { "aria-label": "Strumento" }); if (await finestra("Strumento della traccia", s, [{ testo: "Annulla", valore: null }, { testo: "Cambia", valore: true, tipo: "primo" }])) { const q = ruolo(); q.value = s.value; q.dispatchEvent(new Event("change")); } }) },
      t && { testo: "Lavorazioni", fai: () => menuTraccia(qui, t) }].filter(Boolean)); }, { icona: "altro", solo: true, tipo: "piatto" });
    b.classList.add("solo-stretto");
    return b;
  }
  function mandateDi(k, nome) {
    return h("section", { class: "modulo-fx" }, h("header", null, h("h3", null, `Quanto ne manda ogni traccia`)), h("div", { class: "comandi" }, brano.tracce.map((t) => legami.manopola(["tracce", t.id, "mandate", k], { nome: t.nome.length > 10 ? `${t.nome.slice(0, 9)}…` : t.nome, chi: `${t.nome}, mandata al ${nome}`, colore: "verde" }))));
  }
  function moduliMaster(nome) {
    const rif = sorgenti.filter((s) => s.riferimento && s.stato === "pronta"), viaR = ["master", "abbina", "riferimento_id"], viaA = ["master", "abbina", "attivo"], viaL = ["master", "lufs"];
    const sel = scelta([["", rif.length ? "Scegli" : "Nessun riferimento nel progetto"], ...rif.map((s) => [s.id, s.nome])], "", (v) => stato.insieme("Master, riferimento", (scrivi) => { scrivi(viaR, v ? Number(v) : null); if (!v) scrivi(viaA, false); }), { "aria-label": "Riferimento da imitare" });
    const bA = h("button", { type: "button", class: "tasto acceso", su: { click: () => { const su = !stato.leggi(viaA); if (su && stato.leggi(viaR) === null) { if (rif.length !== 1) { avvisa(rif.length ? "Scegli prima il riferimento da imitare" : "Segna prima una registrazione come riferimento, dalla pagina del progetto"); return; } } stato.insieme("Master, abbina", (scrivi) => { if (su && stato.leggi(viaR) === null) scrivi(viaR, rif[0].id); scrivi(viaA, su); }); } } });
    legami.segui(viaR, (v) => { sel.value = v ?? ""; });
    legami.segui(viaA, (v) => { bA.textContent = v ? "Sì" : "No"; bA.setAttribute("aria-pressed", String(v)); bA.setAttribute("aria-label", `Abbina al riferimento: ${v ? "acceso" : "spento"}`); });
    const lufs = h("div", { class: "comandi" }), bL = h("button", { type: "button", class: "tasto acceso", su: { click: () => stato.imposta(viaL, stato.leggi(viaL) === null ? -14 : null, "Master, volume finale") } });
    let c = false;
    legami.segui(viaL, (v) => { bL.textContent = v === null ? "No" : "Sì"; bL.setAttribute("aria-pressed", String(v !== null)); bL.setAttribute("aria-label", `Porta al volume finale: ${v === null ? "no" : "sì"}`); if ((v !== null) !== c || !lufs.firstChild) { c = v !== null; const m = legami.figlio(); svuota(lufs, c ? m.manopola(viaL, { nome: "LUFS", chi: nome }) : h("p", { class: "piccolo" }, "Il volume resta com'è")); legamiLufs = m; } else legamiLufs?.aggiorna(); });
    const quanto = h("p", { class: "piccolo" }), perBanda = h("p", { class: "piccolo" }), comeAbbina = h("p", { class: "piccolo" });
    const gr = riduzione("limiter", () => audio.limiter && { riduzioni: { limiter: audio.limiter } });
    let n = 0, r = [0, 0, 0];
    const racconta = () => {
      gr.passo();
      const l = audio.limiter;
      if (l) r = r.map((x, k) => Math.max(l.bande[k], x * 0.97));
      if (n++ % 15) return;
      const v = audio.volumeFinale;
      quanto.textContent = stato.leggi(viaL) === null ? "" : !audio.finale ? "Spento nell'ascolto: accendi Finale" : v.noto !== null ? `${numero(v.noto)} dB, dalla resa di questa versione` : l ? `${numero(v.db)} dB, stimati sul tratto` : "Premi Ascolta per stimarlo";
      perBanda.textContent = stato.leggi(["master", "limiter", "bande"]) !== 3 ? "Un picco di cassa abbassa tutto il mix" : l && audio.finale ? `Bassi ${numero(r[0])}, medi ${numero(r[1])}, alti ${numero(r[2])} dB` : "Scende solo la zona che fa il picco";
      comeAbbina.textContent = !stato.leggi(viaA) || audio.curva ? "" : "Si sente dopo la prima resa di questa versione";
    };
    vivi.add(racconta); racconta();
    return [h("section", { class: "modulo-fx", dati: { parte: "uscita" } }, h("header", null, h("h3", null, "Stereo")), h("div", { class: "comandi" }, legami.manopola(["master", "larghezza"], { chi: nome }), legami.manopola(["master", "mono_sotto_hz"], { chi: nome }))),
      h("section", { class: "modulo-fx", dati: { parte: "uscita" } }, h("header", null, bL, h("h3", null, "Volume finale")), lufs, quanto),
      h("section", { class: "modulo-fx", dati: { parte: "uscita" } }, h("header", null, acceso(["master", "limiter", "attivo"], "Limiter"), h("h3", null, "Limiter"), legami.scelta(["master", "limiter", "bande"], [[1, "Banda unica"], [3, "Tre bande"]], "Limiter, bande"), gr.el), h("div", { class: "comandi" }, legami.manopola(["master", "limiter", "tetto_db"], { nome: "Tetto", chi: "Limiter" }), legami.manopola(["master", "limiter", "rilascio_ms"], { chi: "Limiter" })), perBanda),
      h("section", { class: "modulo-fx", dati: { parte: "uscita" } }, h("header", null, h("h3", null, "Dissolvenze")), h("div", { class: "comandi" }, legami.manopola(["master", "dissolvenza", "inizio_s"], { chi: "Dissolvenza" }), legami.manopola(["master", "dissolvenza", "fine_s"], { chi: "Dissolvenza" }))),
      h("section", { class: "modulo-fx", dati: { parte: "uscita" } }, h("header", null, bA, h("h3", null, "Abbina al riferimento")), h("div", { class: "comandi" }, sel, legami.manopola(["master", "abbina", "intensita"], { chi: nome })), comeAbbina)];
  }
  let legamiLufs = null;

  // ---------------------------------------------------------------- a parole
  const storia = [];
  function paginaParole() {
    const fa = (c, d) => { try { const f = esegui(c, d, stato, brano.tracce); storia.unshift(f.length ? f.join(". ") : "Niente da cambiare: siamo già al limite"); storia.length = Math.min(storia.length, 6); mostraStoria(); } catch (e) { avvisa(e.message); } };
    const frase = h("input", { type: "text", placeholder: "voce più avanti", "aria-label": "Scrivi che cosa vuoi" }), elenco = h("ul", { class: "fatto-cosa", "aria-live": "polite" });
    const mostraStoria = () => svuota(elenco, storia.map((x) => h("li", null, x)));
    const manda = (e) => { e.preventDefault(); const c = capisci(frase.value); if (!c) avvisa("Non capisco. Prova con «voce più avanti», «meno bassi», «più caldo», «più riverbero sulla voce»: una cosa per volta"); else { fa(c.comando, c.d); frase.value = ""; } };
    svuota(dettaglio, h("header", null, h("h2", null, "A parole"), h("form", { class: "gruppo", su: { submit: manda } }, frase, h("button", { type: "submit", class: "pulsante" }, "Fai")), h("span", { class: "piccolo" }, "Ogni comando muove i parametri veri del banco e si annulla con Ctrl+Z")),
      elenco, h("div", { class: "parole" }, COMANDI.map((c) => h("div", { class: "parola" }, h("span", null, c.nome), pulsante(c.meno, () => fa(c, -1), { "aria-label": `${c.nome}: ${c.meno.toLowerCase()}` }), pulsante(c.piu, () => fa(c, 1), { "aria-label": `${c.nome}: ${c.piu.toLowerCase()}` })))));
    mostraStoria();
  }

  // ---------------------------------------------------------------- copia, incolla, ripristina, lavorazioni
  const viaScelto = () => (tracciaDi(scelto) ? ["tracce", scelto] : BUS.includes(scelto) ? ["bus", scelto] : [scelto]);
  function copiaDaQui() {
    const o = stato.leggi(viaScelto());
    if (!o?.eq) return;
    copiate = Object.fromEntries(COPIABILI.filter((k) => k in o).map((k) => [k, o[k]]));
    avvisa("Trattamento copiato: scegli un altro canale e incolla");
    costruisciDettaglio();
  }
  /** Il compressore incollato: sul master non si comanda, e nessuno comanda sé stesso. */
  function comandoBuono(k, via) {
    const { comando_id, ...resto } = k;
    return via[0] === "master" ? resto : { ...resto, comando_id: tracciaDi(comando_id) && comando_id !== via[1] ? comando_id : null };
  }
  function incollaQui() {
    const via = viaScelto(), o = stato.leggi(via);
    if (!copiate || !o?.eq) return;
    stato.insieme("Incolla il trattamento", (scrivi) => { for (const [k, v] of Object.entries(copiate)) if (k in o) scrivi([...via, k], k === "compressore" ? comandoBuono(v, via) : v); });
  }
  function ripristina() {
    const via = viaScelto(), t = tracciaDi(scelto), pred = base(via);
    const nome = t?.nome ?? NOMI_BUS[scelto], cambiato = stato.insieme("Ripristina il canale", (scrivi) => { for (const [k, v] of Object.entries(pred)) if (!["mute", "solo", "automazione"].includes(k)) scrivi([...via, k], v); });
    if (!cambiato) { avvisa(`${nome} è già ai valori di partenza`); return; }
    const dopo = stato.radice;          // l'avviso resta qualche secondo: se intanto si è toccato altro, non è più quello da annullare
    avvisa(`${nome}: valori di partenza`, { azione: { testo: "Annulla", fai: () => { if (stato.radice === dopo) stato.annulla(); else avvisa("Hai già cambiato altro: usa Annulla nella barra"); } } });
  }
  function menuTraccia(ancora, t) {
    const i = brano.tracce.indexOf(t);
    const sposta = conCura(async (d) => { const n = brano.tracce.slice(); n.splice(i, 1); n.splice(i + d, 0, t); for (const [k, x] of n.entries()) if (x.ordine !== k) await cambia(`/tracce/${x.id}`, { ordine: k }); await ricaricaBrano(); });
    menu(ancora, [
      { testo: "Rinomina", fai: conCura(async () => { const n = await chiediTesto("Rinomina la traccia", "Nome", t.nome); if (n) { await cambia(`/tracce/${t.id}`, { nome: n }); await ricaricaBrano(); } }) },
      { testo: "Sposta a sinistra", spento: i === 0, fai: () => sposta(-1) }, { testo: "Sposta a destra", spento: i === brano.tracce.length - 1, fai: () => sposta(1) }, null,
      { testo: "Separa le parti", fai: conCura(() => lavorazioni.separa(t)) }, { testo: "Pulisci rumore, ronzio, clic", fai: conCura(() => lavorazioni.pulisci(t)) },
      { testo: "Dividi sinistra e destra", spento: t.canali < 2, fai: conCura(() => lavorazioni.dividiStereo(t)) },
      { testo: "Ricava la voce per sottrazione", spento: brano.tracce.length < 2, fai: conCura(() => lavorazioni.sottrai(brano.tracce, t)) }, null,
      { testo: "Sposta nel cestino", pericolo: true, spento: brano.tracce.length < 2, fai: conCura(async () => { if (!(await conferma("Sposta nel cestino", `La traccia «${t.nome}» va nel cestino. Le versioni salvate suoneranno senza di lei finché non la rimetti a posto.`, "Sposta nel cestino", "pericolo"))) return; const v = await togli(`/tracce/${t.id}`); await ricaricaBrano(); avvisa(`«${t.nome}» è nel cestino`, { azione: { testo: "Rimetti a posto", fai: conCura(async () => { await crea(`/cestino/${v.id}/ripristina`); await ricaricaBrano(); }) } }); }) },
    ]);
  }
  /** Le tracce sono cambiate sul server: si adegua la storia (tracce nuove mute) e si rifà il banco. */
  const tolteDi = new WeakMap(), tolteOra = new Map();
  async function ricaricaBrano() {
    brano = await leggi(`/brani/${id}`);
    // una traccia tolta può tornare dal cestino: ogni foto della storia tiene da parte i valori che aveva
    const vive = new Set(brano.tracce.map((t) => String(t.id)));
    for (const [k, v] of Object.entries(stato.radice.tracce)) if (!vive.has(k)) tolteOra.set(k, v);
    stato.adegua((r) => {
      const messe = tolteDi.get(r) ?? {}, via = { ...messe, ...Object.fromEntries(Object.entries(r.tracce).filter(([k]) => !vive.has(k))) };
      const nuova = { ...r, tracce: Object.fromEntries(brano.tracce.map((t) => [t.id, r.tracce[t.id] ?? messe[t.id] ?? tolteOra.get(String(t.id)) ?? { ...sc.ruoli[t.ruolo].predefiniti, mute: true }])) };
      tolteDi.set(nuova, via);
      return nuova;
    });
    for (const k of vive) tolteOra.delete(k);
    if (typeof scelto === "number" && !tracciaDi(scelto)) scelto = brano.tracce[0].id;
    audio.prepara(brano.tracce, stato.radice, da, a);
    costruisciCanali(); scegli(scelto, false);
  }
  /** Quanto le parti separate, sommate, ridanno l'originale: sopra -15 dB conviene saperlo prima di usarle. */
  function notaSeparazione(t) {
    const r = t?.dettagli?.separazione?.residuo_db;
    return r == null ? "" : r > -15 ? `Separazione approssimativa: le parti sommate si scostano dall'originale di ${numero(r)} dB, ascoltale prima di usarle` : `Separazione buona: scarto dall'originale ${numero(r)} dB`;
  }
  /** Come questa registrazione è stata messa in pari con le altre del brano. */
  const notaAllineamento = (t) => (t.origine === "ritaglio" && brano.allineamento?.voci?.find((v) => v.sorgente_id === t.sorgente_id)?.testo) || "";
  async function usaNuove(l) {
    const nuove = brano.tracce.filter((t) => l.risultato.tracce.includes(t.id)), madri = new Set(nuove.map((t) => t.madre_id).filter(Boolean)), nomi = brano.tracce.filter((t) => madri.has(t.id)).map((t) => `«${t.nome}»`).join(" e ");
    const nota = nuove.map((t) => t.dettagli?.sottrazione?.testo ?? t.dettagli?.pulizia?.passi?.map((p) => p.testo).join(". ")).concat(notaSeparazione(nuove[0])).filter(Boolean).join(". ");
    const r = await finestra("Tracce nuove", [h("p", null, `Sono arrivate: ${nuove.map((t) => t.nome).join(", ")}. Adesso sono mute.`), nota && h("p", null, nota), nomi && h("p", null, `Usarle vuol dire farle suonare e mettere in muto ${nomi}, altrimenti lo stesso suono si sente due volte.`)],
      [{ testo: "Lasciale mute", valore: false }, { testo: nomi ? `Usale al posto di ${nomi}` : "Falle suonare", valore: true, tipo: "primo" }]);
    if (r) stato.insieme("Usa le tracce nuove", (scrivi) => { for (const t of nuove) scrivi(["tracce", t.id, "mute"], false); for (const m of madri) if (tracciaDi(m)) scrivi(["tracce", m, "mute"], true); });
  }

  // ================================================================ versioni
  const nomeV = (v) => `${v.nome}${v.preferita ? " (preferita)" : ""}`;
  const sceltaV = h("select", { "aria-label": "Versione", su: { change: conCura(async () => { const v = Number(sceltaV.value); sceltaV.value = versione.id; await apriVersione(v); }) } });
  const sporco = h("span", { class: "sporco", role: "status" });
  const mostraVersioni = () => { svuota(sceltaV, versioni.slice().reverse().map((v) => h("option", { value: v.id }, nomeV(v)))); sceltaV.value = versione.id; };
  async function ricaricaVersioni() { versioni = await leggi(`/brani/${id}/versioni`); mostraVersioni(); usaResa(); }
  const segnaIndirizzo = () => history.replaceState(null, "", `#/banco/${id}/${versione.id}`);
  async function apriVersione(vid) {
    if (vid === versione.id && !stato.sporco) return;
    if (stato.sporco) {
      const r = await finestra("Modifiche non salvate", h("p", null, "Aprendo un'altra versione, i cambi fatti a questa si perdono."), [{ testo: "Butta i cambi", valore: "butta" }, { testo: "Resta qui", valore: null }, { testo: "Salva prima", valore: "salva", tipo: "primo" }]);
      if (!r || (r === "salva" && !(await salva()))) return;
    }
    const nuova = await leggi(`/versioni/${vid}`);
    buttaBozza();
    versione = nuova; tolteOra.clear();
    stato.sostituisci(versione.parametri);
    segnaIndirizzo(); mostraVersioni(); usaResa();
    offriBozza().catch(avvisaErrore);
  }
  // la bozza salva i cambi da una caduta del browser: due secondi dopo l'ultimo. `nostra` = scritta o ripresa qui, quindi si può togliere
  let attesaBozza = 0, nostra = false;
  function buttaBozza() { clearTimeout(attesaBozza); if (nostra) bozze.togli(versione.id); nostra = false; }
  function tieniBozza() {
    clearTimeout(attesaBozza);
    attesaBozza = setTimeout(() => { if (!stato.sporco) buttaBozza(); else { nostra = true; bozze.scrivi(versione.id, { quando: Date.now() / 1000, v: sc.v, radice: stato.radice }); } }, 2000);
  }
  async function offriBozza() {
    const vid = versione.id, b = bozze.leggi(vid);
    if (!b) return;
    const ripresa = () => b.v === sc.v && b.radice?.tracce && { ...b.radice, tracce: Object.fromEntries(Object.entries(stato.radice.tracce).map(([k, t]) => [k, b.radice.tracce[k] ?? t])) };
    const r = ripresa();
    if (!r || uguali(r, stato.radice)) return bozze.togli(vid);
    const scelta = await finestra("Cambi non salvati", h("p", null, `Il ${data(b.quando)} «${versione.nome}» aveva cambi mai salvati. Vuoi riprenderli?`), [{ testo: "Butta", valore: "butta" }, { testo: "Riprendi", valore: "riprendi", tipo: "primo" }]);
    if (chiuso || vid !== versione.id) return;
    if (scelta === "butta") bozze.togli(vid);
    if (scelta === "riprendi") { nostra = true; stato.applica(ripresa(), "Riprendi i cambi non salvati"); }
  }
  function nomeNuovo() {
    const base = versione.nome.replace(/ \d+$/, ""), b = versione.origine === "auto" || /^Così com'è$/.test(base) ? "Mix" : base, usati = new Set(versioni.map((v) => v.nome));
    let n = versioni.length;
    while (usati.has(`${b} ${n}`)) n++;
    return `${b} ${n}`;
  }
  async function salva(nome) {
    stato.finisci();
    if (nome === undefined) nome = await chiediTesto("Salva come versione nuova", "Nome", nomeNuovo());
    if (!nome) return false;
    const foto = stato.radice, nuova = await crea(`/brani/${id}/versioni`, { nome, parametri: foto, padre_id: versione.id });
    buttaBozza(); versione = nuova; tolteOra.clear(); stato.segnaSalvata(foto);
    await ricaricaVersioni(); segnaIndirizzo();
    avvisa(`Salvata «${nome}»`, { tipo: "ok" });
    return true;
  }
  async function salvata(perche) {
    if (!stato.sporco) return true;
    return await conferma("Prima si salva", `${perche} parte da una versione salvata, e qui ci sono cambi non salvati.`, "Salva e continua") ? salva() : false;
  }
  const rendi = conCura(async () => { if (await salvata("La resa")) { await lavori.accoda("rendi", { versione_id: versione.id }); avvisa(`Resa di «${versione.nome}» in coda`); } });
  const esporta = conCura(async () => { if (await salvata("L'esportazione")) await lavorazioni.esporta(versione); });
  async function elencoVersioni() {
    const zona = h("div");
    async function mostra() {
      await ricaricaVersioni();
      svuota(zona, versioni.slice().reverse().map((v) => h("div", { class: "lavoro" }, h("div", null, h("strong", null, nomeV(v)), h("p", { class: "dove" }, `${ORIGINI[v.origine]}${v.stile ? `, ${v.stile}` : ""}, ${data(v.creato)}${v.id === versione.id ? ", aperta adesso" : ""}`),
        v.nota && h("p", null, v.nota), v.rese.map((r) => h("p", { class: "piccolo" }, `${lavorazioni.FORMATI[r.formato] ?? r.formato}, ${peso(r.byte)}${r.misure?.lufs !== undefined ? `, ${numero(r.misure.lufs)} LUFS` : ""} `, h("a", { href: `/api/rese/${r.id}/scarica`, download: "" }, "Scarica")))),
      h("div", { class: "gruppo" }, pulsante(v.preferita ? "Preferita" : "Preferisci", conCura(async () => { await cambia(`/versioni/${v.id}`, { preferita: !v.preferita }); await mostra(); }), { icona: "stella", tipo: v.preferita ? "" : "piatto", "aria-pressed": String(v.preferita) }),
        pulsante(`Altro per ${v.nome}`, (e) => { const t = e.currentTarget; menuDentro(t, v, mostra).catch(avvisaErrore); }, { icona: "altro", solo: true, tipo: "piatto" })))));
    }
    await mostra();
    await finestra("Versioni e file", zona, undefined, { larga: true });
  }
  async function menuDentro(ancora, v, poi) {
    const r = await finestra(v.nome, h("p", null, "Che cosa vuoi fare di questa versione?"), [{ testo: "Sposta nel cestino", valore: "via" }, { testo: "Rinomina", valore: "nome" }, { testo: "Apri nel banco", valore: "apri", tipo: "primo" }]);
    if (r === "nome") { const n = await chiediTesto("Rinomina la versione", "Nome", v.nome); if (n) await cambia(`/versioni/${v.id}`, { nome: n }); }
    if (r === "via") { if (v.id === versione.id) throw new Error("È la versione aperta: aprine prima un'altra"); await togli(`/versioni/${v.id}`); avvisa(`«${v.nome}» è nel cestino: si rimette a posto da Impostazioni`); }
    if (r === "apri") { await apriVersione(v.id); ancora.closest("dialog")?.close(); return; }
    await poi();
  }

  // ================================================================ barra e tasti
  const bAnnulla = pulsante("Annulla", () => stato.annulla(), { icona: "annulla", solo: true }), bRipeti = pulsante("Ripeti", () => stato.ripeti(), { icona: "ripeti", solo: true }), bSalva = pulsante("Salva versione", conCura(() => salva()));
  const mostraBarra = () => {
    bAnnulla.disabled = !stato.puoAnnullare; bRipeti.disabled = !stato.puoRipetere;
    bAnnulla.title = stato.puoAnnullare ? `Annulla: ${stato.prossimoAnnulla}` : "Niente da annullare"; bRipeti.title = stato.puoRipetere ? `Ripeti: ${stato.prossimoRipeti}` : "Niente da ripetere";
    const s = stato.sporco; sporco.textContent = s ? "Non salvata" : ""; usaResa(); bSalva.classList.toggle("primo", s); ponte.chiedi();
  };
  const automatico = conCura(() => lavorazioni.automix(brano, sorgenti)), aParole = () => { scegli(scelto === "parole" ? brano.tracce[0].id : "parole", false); mostraVista("canale"); };
  const barra = h("div", { class: "banco-barra" }, h("div", { class: "dove" }, h("a", { class: "pulsante piatto solo", href: `#/progetto/${brano.progetto_id}`, "aria-label": "Torna al progetto", title: "Torna al progetto" }, pulsante("", null, { icona: "indietro" }).firstChild), h("h1", { title: brano.nome }, brano.nome), sceltaV, sporco),
    h("div", { class: "azioni" }, h("span", { class: "gruppo" }, bAnnulla, bRipeti), bSalva, ...[pulsante("Rendi", rendi, { title: "Produce il file vero, con volume finale e limiter" }), pulsante("Mix automatico", automatico), pulsante("A parole", aParole)].map((b) => { b.classList.add("solo-largo"); return b; }),
      pulsante("Altro", (e) => menu(e.currentTarget, [...(stretto.matches ? [{ testo: "Rendi", fai: () => rendi() }, { testo: "Mix automatico", fai: () => automatico() }, { testo: "A parole", fai: aParole }, null] : []), { testo: "Confronta le versioni", fai: () => { location.hash = `#/confronto/${id}`; } }, { testo: "Versioni e file", fai: conCura(elencoVersioni) }, { testo: "Esporta", fai: () => esporta() }, null, { testo: "Scorciatoie da tastiera", fai: aiuto }]), { icona: "altro", solo: true })));
  const aiuto = () => finestra("Scorciatoie da tastiera", h("ul", { class: "scorciatoie" }, SCORCIATOIE.map(([k, t]) => h("li", null, h("kbd", null, k), h("span", null, t)))), undefined, { larga: true });
  const ordine = () => [...brano.tracce.map((t) => t.id), ...BUS, "riverbero", "eco", "master"];
  function tasti(e) {
    if (document.querySelector("dialog[open], .menu")) return;
    const k = e.key.toLowerCase(), scrive = e.target.closest?.("input[type=text], input[type=number], textarea");
    if (e.ctrlKey || e.metaKey) {
      if (k === "s") { e.preventDefault(); conCura(() => (stato.sporco ? salva() : avvisa("Niente di nuovo da salvare")))(); }
      else if (!scrive && k === "z") { e.preventDefault(); if (e.shiftKey) stato.ripeti(); else stato.annulla(); }
      else if (!scrive && k === "y") { e.preventDefault(); stato.ripeti(); }
      return;
    }
    if (e.altKey || scrive || e.target.closest?.("select") || (k.startsWith("arrow") && e.target.matches?.("input[type=range]"))) return;
    const t = tracciaDi(scelto), i = ordine().indexOf(scelto);
    const canale = t ? ["tracce", t.id] : BUS.includes(scelto) ? ["bus", scelto] : null, nomeC = t?.nome ?? `Bus ${NOMI_BUS[scelto]?.toLowerCase()}`;
    if (k === " ") { if (e.target.closest?.("button, a")) return; alterna(); }
    else if (k === "m" && canale) stato.imposta([...canale, "mute"], !stato.leggi([...canale, "mute"]), `${nomeC}, muto`);
    else if (k === "s" && canale) stato.imposta([...canale, "solo"], !stato.leggi([...canale, "solo"]), `${nomeC}, solo`);
    else if (k === "c") copiaDaQui(); else if (k === "v") incollaQui(); else if (k === "d") cambiaDisegno();
    else if (k === "arrowright" || k === "arrowleft") { const n = ordine()[i + (k === "arrowright" ? 1 : -1)]; if (n !== undefined) scegli(n); }
    else if (/^[1-9]$/.test(k)) { const n = brano.tracce[Number(k) - 1]; if (n) scegli(n.id); }
    else if (k === "?") aiuto();
    else return;
    e.preventDefault();
  }

  // ================================================================ collegamenti
  stato.addEventListener("cambia", ({ detail: { vecchia, nuova } }) => {
    if (vecchia !== nuova) { audio.applica(nuova, vecchia); fissi.aggiorna(); legami.aggiorna(); if (vecchia.tracce !== nuova.tracce || vecchia.bus !== nuova.bus) { zitti(); mostraAuto(); onda.chiedi(); stimaScarto(); } }
    mostraBarra(); tieniBozza();
  });
  audio.addEventListener("stato", mostraAudio);
  audio.addEventListener("errore", (e) => avvisaErrore(e.detail));
  document.addEventListener("keydown", tasti);
  function annuncia(l) {
    if (l.brano_id !== id || l.stato !== "fatto") return false;
    if (l.tipo === "dividi_stereo") { ricaricaBrano().then(() => avvisa("Sinistra e destra sono due tracce nuove, per ora mute", { tipo: "ok" })).catch(avvisaErrore); return true; }
    if (["separa", "pulisci", "sottrai"].includes(l.tipo)) { ricaricaBrano().then(() => usaNuove(l)).catch(avvisaErrore); return true; }
    if (["automix", "rendi", "esporta"].includes(l.tipo)) {
      ricaricaVersioni().catch(avvisaErrore);
      if (l.tipo === "automix") avvisa(`Mix automatico: ${quante(l.risultato.versioni.length, "versione nuova", "versioni nuove")}`, { tipo: "ok", azione: { testo: "Confronta", fai: () => { location.hash = `#/confronto/${id}`; } } });
      else if (l.tipo === "rendi") avvisa("Resa pronta", { tipo: "ok", azione: { testo: "Ascolta nel confronto", fai: () => { location.hash = `#/confronto/${id}`; } } });
      else avvisa("File pronto", { tipo: "ok", azione: { testo: "Scarica", fai: () => { const x = h("a", { href: `/api/rese/${l.risultato.resa_id}/scarica`, download: "" }); document.body.append(x); x.click(); x.remove(); } } });
      return true;
    }
    return false;
  }

  audio.prepara(brano.tracce, stato.radice, da, a);
  costruisciCanali(); mostraVersioni(); mostraBarra(); mostraTratto();
  const zoom = onda.comandi();
  for (const x of [bDisegna, bAuto, nota, zoom]) x.classList.add("del-tratto");
  const el = h("div", { class: "banco" }, barra, ponte.el, h("div", { class: "banco-onda" }, onda.el), h("div", { class: "trasporto" }, bSuona, ora, h("span", { class: "gruppo del-tratto" }, h("span", { class: "piccolo" }, "In ciclo da"), cDa, h("span", { class: "piccolo" }, "a"), cA), bDisegna, bAuto, nota,
    zoom, h("div", { class: "sala" }, h("label", { class: "ascolto" }, "Ascolto", volume), bFinale, bMono, bAttenua)), dettaglio, canali, viste);
  mostraVista("fader");
  mostraAudio(); usaResa(); stimaScarto();
  return { titolo: brano.nome, el, annuncia, sporco: () => { stato.finisci(); return stato.sporco; }, salva: () => salva(), butta: buttaBozza, indirizzo: () => `banco/${id}/${versione.id}`,
    pronta() { document.body.classList.add("con-banco"); scegli(scelto); offriBozza().catch(avvisaErrore); }, stato, audio,
    chiudi() { chiuso = true; clearTimeout(attesaBozza); document.removeEventListener("keydown", tasti); cancelAnimationFrame(giro); audio.chiudi(); onda.butta(); ponte.butta(); stretto.removeEventListener("change", mostraScheda); for (const g of daButtare) g.butta(); } };
}
