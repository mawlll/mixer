// Confronto fra versioni, originale e riferimento: stesso punto, stesso volume, anche alla cieca.
import { h, svuota, pulsante, conCura, avvisa, avvisaErrore, tempo, numero, valoreTesto, limita, spunta, scelta as menu } from "../dom.js";
import { leggi, byte, cambia, schema, lavori, aperto } from "../api.js";
import { Onda, tratto, testina } from "../onda.js";
import { Confronto, trattoWav } from "../audio/confronto.js";

const NOMI = { voci: "Bus voci", batteria: "Bus batteria", strumenti: "Bus strumenti", riverbero: "Riverbero", eco: "Eco", master: "Master" };
const LETTERE = "ABCDEFGHI", TETTO = LETTERE.length - 3;      // versioni insieme: tre posti sono per originale, riferimento e differenza

function motiviDi(v, brano) {
  if (!v.motivi.length) return h("p", { class: "vuoto" }, "Questa versione è fatta a mano: non ha motivi da mostrare.");
  const gruppi = new Map();
  for (const m of v.motivi) (gruppi.get(m.traccia) ?? gruppi.set(m.traccia, []).get(m.traccia)).push(m);
  const val = (x, u) => (x === null || x === undefined ? "" : typeof x === "boolean" ? (x ? "sì" : "no") : typeof x === "number" ? `${valoreTesto(x, { unita: u ?? "", min: -99, max: 99, nome: "Soglia", passo: 0.1 })}${u === "dB" || u === "LUFS" ? ` ${u}` : ""}` : String(x));
  return h("div", { class: "motivi" }, [...gruppi].map(([t, voci]) => h("section", null, h("h3", null, NOMI[t] ?? brano.tracce.find((x) => x.id === Number(t))?.nome ?? "Traccia tolta"),
    h("ul", null, voci.map((m) => h("li", null, h("span", null, m.cosa), h("span", { class: "valore-m" }, val(m.valore, m.unita)), h("span", null, m.perche, m.misura && h("span", { class: "misura" }, ` Misura: ${m.misura.nome} ${val(m.misura.valore, m.misura.unita)}.`))))))));
}

export async function apri([id]) {
  const [sc, brano] = await Promise.all([schema(), leggi(`/brani/${id}`)]);
  if (brano.stato !== "pronto") throw new Error("Il brano non è ancora pronto");
  const sorgenti = await leggi(`/progetti/${brano.progetto_id}/sorgenti`);
  let versioni = await leggi(`/brani/${id}/versioni`), cieca = null, scelta = null, aperta = null, sottratta = null, mixScelto = null, toccata = false;
  const D = brano.durata_s, MAX = sc.limiti.anteprima_max_s, c = new Confronto(), tolte = new Set();
  let da = D > 60 ? Math.floor(D * 0.3) : 0, a = Math.min(D, da + 45);
  const decodifica = (via) => async (ctx, x, y, segnale) => ctx.decodeAudioData(await byte(via(x, y), { segnale }));
  const ascolto = (v) => v.rese.find((r) => r.ascolto);

  const rese = () => versioni.filter(ascolto);
  // il riferimento da ascoltare è quello imitato dall'ultimo mix reso; se nessuno ne imita uno, il primo segnato
  const ultima = rese().filter((v) => v.origine === "auto").at(-1), imitato = ultima && (await leggi(`/versioni/${ultima.id}`)).parametri.master.abbina.riferimento_id;
  // di partenza le ultime: le altre si aggiungono a mano
  const recenti = rese().slice(-5).map((v) => v.id);
  for (const v of rese()) if (!recenti.includes(v.id)) tolte.add(`v${v.id}`);
  function voci() {
    const f = rese().filter((v) => !tolte.has(`v${v.id}`)).slice(-TETTO).map((v) => ({ chiave: `v${v.id}r${ascolto(v).id}`, nome: v.nome, versione: v, resa: ascolto(v), carica: async (ctx, x, y, segnale) => {
      const { canali, fs } = await trattoWav(`/rese/${ascolto(v).id}/audio`, x, y, segnale), b = ctx.createBuffer(canali.length, canali[0].length, fs);
      canali.forEach((d, i) => b.copyToChannel(d, i));
      return b;
    } }));
    // il primo ritaglio detta i tempi del brano; con le tracce separate all'origine non c'è un «originale» intero
    const o = brano.ritagli.length === 1 || brano.ritagli[0]?.ruolo === "mix_stereo" ? brano.ritagli[0] : null, so = o && sorgenti.find((s) => s.id === o.sorgente_id && s.stato === "pronta");
    if (so) f.push({ chiave: "originale", nome: "Originale", nota: `La registrazione di partenza, «${so.nome}»`, carica: decodifica((x, y) => `/sorgenti/${so.id}/audio?da=${o.da + x}&a=${o.da + y}`) });
    const pronte = sorgenti.filter((s) => s.stato === "pronta"), r = pronte.find((s) => s.id === imitato) ?? pronte.find((s) => s.riferimento);
    // il riferimento è un'altra canzone: se ne prende un tratto lungo uguale, dal cuore del pezzo
    if (r) f.push({ chiave: "riferimento", nome: "Riferimento", nota: `Un altro brano, «${r.nome}»: si ascolta per il suono`, carica: decodifica((x, y) => { const l = Math.min(y - x, r.durata_s), i = limita(r.durata_s * 0.35, 0, r.durata_s - l); return `/sorgenti/${r.id}/audio?da=${i}&a=${i + l}`; }) });
    const mix = f.filter((v) => v.versione);
    if (so && mix.length) {
      const m = mix.find((v) => v.versione.id === sottratta) ?? ultimoMix(mix);
      f.push({ chiave: `differenza-${m.chiave}`, nome: "Differenza", meno: [m.chiave, "originale"], di: m, nota: "Solo quello che il mix ha cambiato: mix meno originale, a volume pari" });
    }
    return f;
  }
  const ultimoMix = (l) => l.findLast((v) => v.versione?.origine === "auto") ?? l.findLast((v) => v.versione);
  /** Il mix dei due bottoni: l'ultimo scelto a mano, se no l'ultimo automatico. */
  const mixDiretto = () => elenco.find((v) => v.versione && v.versione.id === mixScelto) ?? ultimoMix(elenco);
  /** Le voci suonano già tutte insieme: qui se ne apre una e si chiudono le altre, senza fermare niente. */
  function scegliVoce(v) { toccata = true; if (v.versione) mixScelto = v.versione.id; c.scegli(v.chiave); }
  const daGiudicare = () => elenco.filter((v) => !v.meno);       // alla cieca la differenza si riconoscerebbe subito
  let elenco = voci();
  /** Una versione resa di nuovo ha una chiave nuova: alla cieca resta al suo posto. Se le voci non sono più quelle, si smette. */
  function seguiCieca() {
    if (!cieca) return;
    const testa = (k) => (k.startsWith("v") ? k.split("r")[0] : k), nuove = cieca.map((k) => elenco.find((v) => testa(v.chiave) === testa(k))?.chiave);
    if (nuove.length === daGiudicare().length && nuove.every(Boolean)) { cieca = nuove; return; }
    cieca = null;
    avvisa("Le voci da confrontare sono cambiate: l'ascolto alla cieca è finito");
  }
  const prepara = () => { elenco = voci(); seguiCieca(); c.prepara(elenco, da, a).then(() => { if (!toccata && !cieca && !c.carico) { const m = mixDiretto(); if (m) c.scegli(m.chiave); } }).catch(avvisaErrore); mostra(); };
  /** Ordine mostrato: alla cieca è mescolato e i nomi spariscono. */
  const inOrdine = () => (cieca ? cieca.map((k) => elenco.find((v) => v.chiave === k)) : elenco);

  // ---------------------------------------------------------------- onda e trasporto
  const onda = new Onda({ via: `/tracce/${brano.tracce[0].id}/picchi`, durata: D, nome: "Tratto da confrontare: trascina per cambiarlo", sopra: (g, o, k, w, alto) => { tratto(g, o, k, w, alto, da, a); testina(g, o, k, alto, c.posizione()); },
    giu: (t0) => { const era = [da, a]; let mosso = false; return { muovi(t) { mosso ||= Math.abs(onda.x(t) - onda.x(t0)) > 3; if (!mosso) return; const l = limita(Math.abs(t - t0), 3, MAX); da = limita(t < t0 ? t0 - l : t0, 0, D - 1); a = Math.min(D, da + l); onda.chiedi(); }, fine(tolto) { if (tolto) [da, a] = era; if (mosso) prepara(); else if (t0 >= da && t0 < a) c.vai(t0); else { const l = a - da; da = limita(t0, 0, Math.max(0, D - l)); a = Math.min(D, da + l); prepara(); } } }; },
    tasto: (e) => { if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return false; c.vai(limita(c.posizione() + (e.key === "ArrowRight" ? 1 : -1), da, a - 0.05)); return true; } });
  const bSuona = h("button", { type: "button", class: "pulsante primo suona", su: { click: () => (c.suona ? c.ferma() : c.avvia()) } }), ora = h("span", { class: "tempo-ora", role: "timer", "aria-live": "off" }), nota = h("span", { class: "piccolo", role: "status" });
  const suonaVoce = (v) => { if (!v) return; scegliVoce(v); if (!c.suona) c.avvia(); };
  const bOriginale = h("button", { type: "button", class: "pulsante", su: { click: () => suonaVoce(elenco.find((v) => v.chiave === "originale")) } }, "Originale"), bMix = h("button", { type: "button", class: "pulsante", su: { click: () => suonaVoce(mixDiretto()) } });
  const diretto = h("div", { class: "diretto", role: "group", "aria-label": "Passa fra originale e mix senza fermare" }, bOriginale, bMix);
  function mostraDiretto() {
    const m = mixDiretto(), pronta = (k) => !!c.voci.find((v) => v.chiave === k)?.buffer;
    diretto.hidden = !!cieca || !m || !elenco.some((v) => v.chiave === "originale");
    if (diretto.hidden) return;
    bMix.textContent = `Mix: ${m.nome} (${LETTERE[elenco.indexOf(m)]})`;
    for (const [b, k] of [[bOriginale, "originale"], [bMix, m.chiave]]) { b.disabled = !pronta(k); b.setAttribute("aria-pressed", String(c.attuale === k)); }
  }
  const volume = h("input", { type: "range", min: -30, max: 6, step: 1, value: 0, "aria-label": "Volume d'ascolto", su: { input: () => c.volume(volume.valueAsNumber <= -30 ? 0 : 10 ** (volume.valueAsNumber / 20)) } });
  let giro = 0;
  const passo = () => { ora.textContent = tempo(c.posizione(), true); onda.chiedi(); if (c.suona) giro = requestAnimationFrame(passo); };

  // ---------------------------------------------------------------- voci
  const lista = h("div", { class: "voci-ab" }), altre = h("div", { class: "dentro" }), comandi = h("div", { class: "azioni" }), motivi = h("section", { class: "sezione" });
  function distanza(d) {
    const o = c.voci.find((x) => x.chiave === "originale");
    if (!Number.isFinite(o?.lufs)) return "Nel tratto l'originale è muto: qui si sente il mix intero";
    if (d.lufs === null) return "Nel tratto non c'è differenza che si senta";
    const x = d.lufs - o.lufs;
    return `Nel tratto è ${numero(Math.abs(x))} dB ${x < 0 ? "sotto" : "sopra"} l'originale`;
  }
  function riga(v, i) {
    const stato = c.voci.find((x) => x.chiave === v.chiave), attuale = c.attuale === v.chiave, nascosta = !!cieca;
    const m = v.resa?.misure ?? {};
    const misure = stato?.errore ? h("span", { class: "testo-errore" }, stato.errore) : !stato?.buffer ? "Carico" : nascosta ? "Nome nascosto" : [
      v.nota ? `${v.nota}. ` : "", v.versione?.stile ? `Stile ${v.versione.stile}. ` : "", v.resa ? `File ${numero(m.lufs)} LUFS, picco ${numero(m.picco_vero_db)} dBTP. ` : "",
      v.meno ? distanza(stato) : `Nel tratto ${numero(stato.lufs)} LUFS${c.pari && Number.isFinite(stato.correzione) && stato.lufs !== null ? `, portata a ${numero(c.meta)}` : ""}`];
    return h("div", { class: `voce-ab ${attuale ? "ora" : ""}`, dati: { chiave: nascosta ? "" : v.chiave } }, h("button", { type: "button", class: "chiama", "aria-pressed": String(attuale), "aria-label": `Ascolta ${LETTERE[i]}${nascosta ? "" : `, ${v.nome}`}`, disabled: !stato?.buffer, su: { click: () => { scegliVoce(v); if (!c.suona) c.avvia(); } } }, LETTERE[i]),
      h("div", null, h("div", { class: "nome" }, nascosta ? `Voce ${LETTERE[i]}` : v.nome, !nascosta && v.versione?.preferita && h("span", { class: "segno ok" }, "Preferita")), h("div", { class: "misure" }, misure)),
      h("div", { class: "azioni fare" }, v.meno ? menuDifferenza(v) : nascosta ? pulsante("Scelgo questa", () => { scelta = v.chiave; cieca = null; mostra(); avvisa(`Hai scelto «${v.nome}»`); }) : v.versione && [
        pulsante(v.versione.preferita ? "Non preferire più" : "Preferisci", conCura(async () => { await cambia(`/versioni/${v.versione.id}`, { preferita: !v.versione.preferita }); await ricarica(); }), { tipo: scelta === v.chiave && !v.versione.preferita ? "primo" : "" }),
        v.versione.n_motivi > 0 && pulsante("Perché suona così", conCura(async () => { aperta = await leggi(`/versioni/${v.versione.id}`); mostraMotivi(); motivi.scrollIntoView({ block: "start" }); })),
        pulsante("Apri nel banco", () => { location.hash = `#/banco/${id}/${v.versione.id}`; }), pulsante("Togli dal confronto", () => { tolte.add(`v${v.versione.id}`); prepara(); }, { icona: "chiudi", solo: true, tipo: "piatto" })]));
  }
  function menuDifferenza(v) {
    const m = menu(elenco.flatMap((x, i) => (x.versione ? [[x.versione.id, `${LETTERE[i]}, ${x.nome}`]] : [])), v.di.versione.id);
    m.setAttribute("aria-label", "Mix da cui togliere l'originale");
    m.addEventListener("change", () => { sottratta = mixScelto = Number(m.value); prepara(); });
    return m;
  }
  function mostra() {
    mostraDiretto();
    const fuoco = lista.contains(document.activeElement) ? [...lista.querySelectorAll("button, select")].indexOf(document.activeElement) : -1;
    svuota(lista, elenco.length ? inOrdine().map(riga) : h("p", { class: "vuoto" }, "Non c'è ancora niente da confrontare: rendi almeno una versione."));
    if (fuoco >= 0) lista.querySelectorAll("button, select")[fuoco]?.focus({ preventScroll: true });
    svuota(bSuona, ...pulsante(c.suona ? "Ferma" : "Ascolta", null, { icona: c.suona ? "ferma" : "suona" }).childNodes);
    bSuona.disabled = !c.voci.some((v) => v.buffer) || c.carico;
    nota.textContent = c.carico ? "Carico il tratto e misuro il volume" : c.pari && c.meta !== null && c.meta !== undefined ? `Tutte a ${numero(c.meta)} LUFS` : c.pari ? "" : "Ognuna al suo volume";
    const mancano = versioni.filter((v) => !ascolto(v) || tolte.has(`v${v.id}`));
    altre.hidden = !!cieca || !mancano.length;
    svuota(altre, h("table", { class: "elenco" }, h("tbody", null, mancano.map((v) => {
      const l = [...lavori.aperti.values()].find((x) => x.tipo === "rendi" && x.parametri.versione_id === v.id);
      return h("tr", null, h("td", { class: "nome" }, v.nome), h("td", { class: "altri" }, l ? `Resa ${l.stato === "in_corso" ? `${Math.round(l.progresso * 100)}%` : "in coda"}` : ascolto(v) ? "Pronta" : "Da rendere"), h("td", { class: "fare" }, l ? null : ascolto(v)
        ? pulsante("Aggiungi al confronto", () => { tolte.delete(`v${v.id}`); prepara(); }, { disabled: elenco.filter((x) => x.versione).length >= TETTO }) : pulsante("Rendi", conCura(async () => { await lavori.accoda("rendi", { versione_id: v.id }); mostra(); }))));
    }))));
    svuota(comandi, spunta("Volume pari", c.pari, (v) => c.volumePari(v)), pulsante(cieca ? "Mostra i nomi" : "Ascolta alla cieca", () => {
      if (cieca) cieca = null;
      else { cieca = daGiudicare().map((v) => v.chiave); for (let i = cieca.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [cieca[i], cieca[j]] = [cieca[j], cieca[i]]; } scelta = null; aperta = null; mostraMotivi(); if (!c.pari) c.volumePari(true); c.scegli(cieca[0]); }
      mostra();
    }, { disabled: daGiudicare().length < 2 }));
    if (cieca) comandi.querySelector("input").disabled = true;
  }
  function mostraMotivi() { motivi.hidden = !aperta; if (aperta) svuota(motivi, h("header", null, h("h2", null, `Perché «${aperta.nome}» suona così`), pulsante("Chiudi", () => { aperta = null; mostraMotivi(); }, { tipo: "piatto" })), h("div", { class: "dentro" }, motiviDi(aperta, brano))); }
  async function ricarica() { versioni = await leggi(`/brani/${id}/versioni`); prepara(); }

  c.addEventListener("stato", () => { mostra(); cancelAnimationFrame(giro); passo(); });
  const suLavoro = ({ detail: l }) => { if (l.brano_id !== id) return; if (aperto(l)) mostra(); else ricarica().catch(avvisaErrore); };
  lavori.addEventListener("lavoro", suLavoro);
  const tasti = (e) => {
    if (document.querySelector("dialog[open]") || e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.("input[type=text], select, textarea")) return;
    const i = LETTERE.toLowerCase().indexOf(e.key.toLowerCase()), n = /^[1-9]$/.test(e.key) ? Number(e.key) - 1 : i;
    if (e.key === " ") { if (e.target.closest?.("button, a, input")) return; if (c.suona) c.ferma(); else c.avvia(); }
    else if (e.key.length === 1 && n >= 0 && inOrdine()[n]) scegliVoce(inOrdine()[n]);
    else if (!cieca && !diretto.hidden && "om".includes(e.key.toLowerCase())) scegliVoce(e.key.toLowerCase() === "o" ? elenco.find((v) => v.chiave === "originale") : mixDiretto());
    else return;
    e.preventDefault();
  };
  document.addEventListener("keydown", tasti);
  mostraMotivi(); prepara(); passo();
  return { titolo: `Confronto ${brano.nome}`, confronto: c, annuncia: (l) => l.brano_id === id && l.stato === "fatto" && l.tipo === "rendi",
    el: h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("a", { class: "sopra", href: `#/progetto/${brano.progetto_id}` }, "Torna al progetto"), h("h1", null, `Confronto: ${brano.nome}`)), pulsante("Apri il banco", () => { location.hash = `#/banco/${id}`; })),
      h("section", { class: "onda-c" }, onda.el, h("div", { class: "barra" }, bSuona, diretto, ora, nota, h("span", { class: "cresce" }), h("label", { class: "spunta" }, "Ascolto", volume))),
      h("section", { class: "sezione" }, h("header", null, h("h2", null, "Che cosa ascolti"), comandi), h("div", { class: "dentro" }, h("p", { class: "piccolo" }, "Tasti A, B, C per passare dall'una all'altra senza perdere il punto, O per l'originale, M per il mix, spazio per fermare."), lista), altre), motivi),
    chiudi() { document.removeEventListener("keydown", tasti); lavori.removeEventListener("lavoro", suLavoro); cancelAnimationFrame(giro); c.chiudi(); onda.butta(); } };
}
