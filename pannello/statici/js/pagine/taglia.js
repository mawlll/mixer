// Taglia: dalla registrazione lunga ai brani. Onda con zoom, tratto scelto, proposte automatiche.
import { h, svuota, pulsante, conCura, finestra, campo, scelta, avvisa, avvisaErrore, tempo, leggiTempo, numero, limita, quante } from "../dom.js";
import { leggi, crea, schema, lavori, aperto, sorgentiDi } from "../api.js";
import { Onda, RIGHELLO, tratto, testina } from "../onda.js";

const TIPI = { brano: "Brano", spezzone: "Spezzone", parlato: "Parlato" };

export async function apri([id]) {
  const [sc, s] = await Promise.all([schema(), leggi(`/sorgenti/${id}`)]);
  if (s.stato !== "pronta") throw new Error("La registrazione non è ancora pronta: aspetta la fine dell'analisi");
  const MAX = sc.limiti.durata_max_brano_s, durata = s.durata_s, ruoli = Object.entries(sc.ruoli).map(([k, r]) => [k, r.nome]);
  let da = 0, a = Math.min(durata, MAX, Math.max(60, durata * 0.02)), proposte = [], ora = -1;
  const scelte = new Map();                                            // indice -> nome
  const suono = new Audio();
  suono.preload = "none";
  let base = 0;                                                        // secondo della registrazione dove comincia il pezzo chiesto
  const qui = () => base + suono.currentTime;

  // ---------------------------------------------------------------- onda
  const bordi = (t, tolleranza) => [["da", da], ["a", a]].map(([k, v]) => [k, Math.abs(v - t)]).filter(([, d]) => d < tolleranza).sort((x, y) => x[1] - y[1])[0]?.[0];
  const imposta = (x, y) => { da = limita(Math.min(x, y), 0, durata); a = limita(Math.max(x, y), 0, durata); if (a - da < 1) a = Math.min(durata, da + 1); ora = -1; aggiorna(); };
  const fasce = (c, o, k, w) => proposte.forEach((p, i) => {
    const x0 = o.x(p.da), x1 = o.x(p.a);
    if (x1 < 0 || x0 > w) return;
    c.fillStyle = p.tipo === "brano" ? k.verde : k.segno2; c.globalAlpha = i === ora ? 1 : 0.7;
    c.fillRect(x0, RIGHELLO + 1, Math.max(2, x1 - x0 - 1), 5); c.globalAlpha = 1;
    if (x1 - x0 > 26) { c.fillStyle = k.segno; c.fillText(String(i + 1), Math.max(2, x0 + 3), RIGHELLO + 15); }
  });
  const onda = new Onda({ via: `/sorgenti/${id}/picchi`, durata, nome: "Registrazione: trascina per scegliere un tratto, frecce per spostare la testina, I e O per inizio e fine",
    sopra: (c, o, k, w, alto) => { fasce(c, o, k, w); tratto(c, o, k, w, alto, da, a); testina(c, o, k, alto, qui()); },
    giu: (t) => {
      const b = bordi(t, 8 / onda.tela.w * (onda.a - onda.da)), t0 = t, prima = [da, a];
      let mosso = false;
      return { muovi: (u) => { mosso ||= Math.abs(onda.x(u) - onda.x(t0)) > 3; if (!mosso) return; if (b === "da") imposta(u, a); else if (b === "a") imposta(da, u); else imposta(t0, u); },
        fine: (tolto) => { if (tolto) imposta(...prima); else if (!mosso) vai(t0); } };
    },
    tasto: (e) => {
      const passo = e.shiftKey ? 0.1 : (onda.a - onda.da) / 50, k = e.key.toLowerCase();
      if (k === "arrowleft" || k === "arrowright") vai(limita(qui() + (k === "arrowright" ? passo : -passo), 0, durata - 0.1)); else if (k === "i") imposta(qui(), Math.max(a, qui() + 1)); else if (k === "o") imposta(Math.min(da, qui()), qui()); else return false;
      return true;
    }, suVista: () => mappa?.chiedi() });
  onda.centro = () => (da >= onda.da && da <= onda.a ? da : (onda.da + onda.a) / 2);
  const mappa = durata > 120 ? new Onda({ via: `/sorgenti/${id}/picchi`, durata, nome: "Registrazione intera: clic per andare in un punto",
    sopra: (c, o, k, w, alto) => { fasce(c, o, k, w); c.strokeStyle = k.accento; c.lineWidth = 2; const x = o.x(onda.da); c.strokeRect(x + 1, 1, Math.max(4, o.x(onda.a) - x - 2), alto - 2); testina(c, o, k, alto, qui()); },
    giu: (t) => { const l = onda.a - onda.da, sposta = (u) => onda.vista(u - l / 2, u + l / 2); sposta(t); return { muovi: sposta }; } }) : null;
  mappa?.el.classList.add("mappa");

  // ---------------------------------------------------------------- ascolto
  function carica(t) {
    base = Math.max(0, t);
    // pezzi da 10 minuti: anche una registrazione di ore parte subito
    suono.src = `/api/sorgenti/${id}/audio?da=${base.toFixed(3)}&a=${Math.min(durata, base + 600).toFixed(3)}`;
  }
  const suona = () => suono.play().catch((e) => { if (e.name !== "AbortError") avvisa("Il tratto non si riesce ad ascoltare", { tipo: "errore" }); });
  function vai(t) { const stava = !suono.paused; carica(t); if (stava) suona(); mostraTempo(); }
  let finoA = null;
  function alterna(solo) {
    if (!suono.paused) { suono.pause(); return; }
    finoA = solo ? a : null;
    if (solo || !suono.src) carica(da);
    suona();
  }
  const tempoOra = h("span", { class: "tempo-ora", role: "timer", "aria-live": "off" });
  const bSuona = pulsante("Ascolta", () => alterna(false), { icona: "suona" }), bTratto = pulsante("Ascolta il tratto", () => { suono.pause(); alterna(true); });
  let giro = 0;
  const mostraTempo = () => { tempoOra.textContent = tempo(qui(), true); onda.chiedi(); mappa?.chiedi(); };
  const passo = () => { mostraTempo(); if (finoA !== null && qui() >= finoA) suono.pause(); if (!suono.paused) giro = requestAnimationFrame(passo); };
  const statoSuono = () => { svuota(bSuona, ...pulsante(suono.paused ? "Ascolta" : "Ferma", null, { icona: suono.paused ? "suona" : "ferma" }).childNodes); cancelAnimationFrame(giro); if (!suono.paused) passo(); };
  suono.addEventListener("play", statoSuono); suono.addEventListener("pause", statoSuono);
  suono.addEventListener("ended", () => { if (qui() < durata - 1) { carica(qui()); suona(); } });

  // ---------------------------------------------------------------- tratto
  const cDa = h("input", { type: "text", class: "tempo" }), cA = h("input", { type: "text", class: "tempo" }), lungo = h("span");
  const daCampo = () => { const x = leggiTempo(cDa.value), y = leggiTempo(cA.value); if (Number.isNaN(x) || Number.isNaN(y) || y <= x || y > durata + 1) { avvisa("Tempi non validi: scrivi per esempio 12:05,3", { tipo: "errore", resta: false }); aggiorna(); } else imposta(x, y); };
  cDa.addEventListener("change", daCampo); cA.addEventListener("change", daCampo);
  function aggiorna() {
    cDa.value = tempo(da, true); cA.value = tempo(a, true);
    const troppo = a - da > MAX;
    lungo.textContent = troppo ? `${tempo(a - da)}: un brano dura al massimo ${MAX / 60} minuti` : `Durata ${tempo(a - da, true)}`;
    lungo.className = troppo ? "testo-errore" : "";
    bCrea.disabled = troppo;
    for (const [i, r] of [...lista.querySelectorAll(".proposta")].entries()) r.classList.toggle("ora", i === ora);
    onda.chiedi(); mappa?.chiedi();
  }
  async function creaBrano() {
    const altre = (await sorgentiDi(s.progetto_id)).filter((x) => x.id !== id && x.stato === "pronta" && !x.riferimento);
    const nome = h("input", { type: "text", maxlength: 120, autofocus: true }), ruolo = scelta(ruoli, "mix_stereo"), zona = h("div", { class: "modulo" }), extra = [];
    const aggiungi = () => {
      const q = scelta(altre.map((x) => [x.id, x.nome]), altre[0].id), r = scelta(ruoli, "ambiente"), x = h("input", { type: "text", value: tempo(da, true) }), y = h("input", { type: "text", value: tempo(a, true) });
      const v = { q, r, x, y };
      extra.push(v);
      const riga = h("div", { class: "riga-campi" }, campo("Registrazione", q), campo("Contiene", r), campo("Da", x), campo("A", y), pulsante("Togli", () => { extra.splice(extra.indexOf(v), 1); riga.remove(); }, { tipo: "piatto" }));
      zona.append(riga); q.focus();
    };
    const fatto = await finestra("Nuovo brano", [h("p", null, `Da ${tempo(da, true)} a ${tempo(a, true)} di «${s.nome}».`), campo("Nome del brano", nome), campo("Questa registrazione contiene", ruolo), zona,
      altre.length > 0 && h("div", { class: "modulo" }, h("p", { class: "aiuto" }, "Se lo stesso momento è stato registrato anche da un altro apparecchio, aggiungilo: i due si allineano da soli. Basta un tratto indicativo."), pulsante("Aggiungi un'altra registrazione", aggiungi, { icona: "piu" }))],
    [{ testo: "Annulla", valore: null }, { testo: "Crea il brano", tipo: "primo", valore: true, controlla: async () => {
      if (!nome.value.trim()) throw new Error("Scrivi un nome");
      const ritagli = [{ sorgente_id: id, da, a, ruolo: ruolo.value }, ...extra.map((v) => ({ sorgente_id: Number(v.q.value), da: leggiTempo(v.x.value), a: leggiTempo(v.y.value), ruolo: v.r.value }))];
      if (ritagli.some((r) => Number.isNaN(r.da) || Number.isNaN(r.a) || r.a <= r.da)) throw new Error("Controlla i tempi: scrivi per esempio 12:05,3");
      await crea(`/progetti/${s.progetto_id}/brani`, { nome: nome.value.trim(), ritagli });
    } }], { larga: true });
    if (fatto) avvisa("Brano in preparazione", { azione: { testo: "Vai al progetto", fai: () => { location.hash = `#/progetto/${s.progetto_id}`; } } });
  }
  const bCrea = pulsante("Crea un brano dal tratto", conCura(creaBrano), { icona: "forbici", tipo: "primo" });

  // ---------------------------------------------------------------- proposte
  const lista = h("div"), testaP = h("div", { class: "azioni" }), fatti = h("div", { class: "azioni" });
  const lavoro = () => [...lavori.aperti.values()].find((l) => l.tipo === "trova_brani" && l.sorgente_id === id);
  async function cerca() {
    const c = sc.lavori.trova_brani.campi, sens = h("input", { type: "range", min: 0, max: 1, step: 0.05, value: c.sensibilita.predefinito }), mi = h("input", { type: "text", value: tempo(c.durata_min_s.predefinito) }), ma = h("input", { type: "text", value: tempo(c.durata_max_s.predefinito) });
    await finestra("Trova i brani", [h("p", null, "Cerco le pause fra un brano e l'altro e propongo i tagli. Niente si crea finché non lo dici tu."), campo("Sensibilità", sens, "Più alta: stacca anche alle pause brevi"), h("div", { class: "riga-campi" }, campo("Durata minima", mi), campo("Durata massima", ma))],
      [{ testo: "Annulla", valore: null }, { testo: "Cerca", tipo: "primo", valore: true, controlla: async () => {
        const x = leggiTempo(mi.value), y = leggiTempo(ma.value);
        if (Number.isNaN(x) || Number.isNaN(y)) throw new Error("Scrivi le durate come 1:30");
        await lavori.accoda("trova_brani", { sorgente_id: id, sensibilita: Number(sens.value), durata_min_s: x, durata_max_s: y });
      } }]);
  }
  function mostraProposte(dati) {
    if (dati) {
      proposte = dati.proposte; scelte.clear();
      let n = 0;
      proposte.forEach((p, i) => { if (p.tipo === "brano") scelte.set(i, `Brano ${++n}`); });
    }
    const l = lavoro();
    svuota(testaP, l ? h("span", null, `Cerco i brani: ${Math.round(l.progresso * 100)}%`) : pulsante(proposte.length ? "Cerca di nuovo" : "Trova i brani", conCura(cerca)));
    svuota(lista, proposte.map((p, i) => {
      const nome = h("input", { type: "text", maxlength: 120, value: scelte.get(i) ?? `${TIPI[p.tipo]} ${i + 1}`, "aria-label": `Nome della proposta ${i + 1}`, su: { input: () => { if (scelte.has(i)) scelte.set(i, nome.value); } } });
      const sp = h("input", { type: "checkbox", checked: scelte.has(i), disabled: p.a - p.da > MAX, "aria-label": `Scegli la proposta ${i + 1}`, su: { change: () => { if (sp.checked) scelte.set(i, nome.value); else scelte.delete(i); mostraFatti(); } } });
      return h("div", { class: "proposta" }, sp, nome, h("span", { class: "tempi" }, `${tempo(p.da)} - ${tempo(p.a)} (${tempo(p.a - p.da)})`), h("span", { class: "segno" }, TIPI[p.tipo]),
        pulsante("Vedi", () => { imposta(p.da, p.a); ora = i; onda.vista(p.da - (p.a - p.da) * 0.1, p.a + (p.a - p.da) * 0.1); aggiorna(); }), h("p", { class: "perche" }, `${p.perche}. Fiducia ${Math.round(p.fiducia * 100)}%, ${numero(p.lufs)} LUFS.`));
    }), !proposte.length && !l && h("p", { class: "vuoto" }, "Con un concerto o una prova intera conviene farsi proporre i tagli, poi correggerli a mano sull'onda."));
    mostraFatti(); aggiorna();
  }
  function mostraFatti() {
    svuota(fatti, scelte.size > 0 && pulsante(`Crea ${quante(scelte.size, "brano", "brani")}`, conCura(async () => {
      const voci = [...scelte].sort((x, y) => x[0] - y[0]);
      if (voci.some(([, n]) => !n.trim())) throw new Error("C'è una proposta senza nome");
      for (const [i, n] of voci) { await crea(`/progetti/${s.progetto_id}/brani`, { nome: n.trim(), ritagli: [{ sorgente_id: id, da: proposte[i].da, a: proposte[i].a, ruolo: "mix_stereo" }] }); scelte.delete(i); }
      mostraProposte();
      avvisa(`${quante(voci.length, "brano", "brani")} in preparazione`, { azione: { testo: "Vai al progetto", fai: () => { location.hash = `#/progetto/${s.progetto_id}`; } } });
    }), { tipo: "primo" }));
  }
  const suLavoro = ({ detail: l }) => {
    if (l.tipo !== "trova_brani" || l.sorgente_id !== id) return;
    if (l.stato === "fatto") leggi(`/sorgenti/${id}`).then((x) => mostraProposte(x.proposte)).catch(avvisaErrore);
    else svuota(testaP, aperto(l) ? h("span", null, `Cerco i brani: ${Math.round(l.progresso * 100)}%`) : pulsante("Trova i brani", conCura(cerca)));
  };
  lavori.addEventListener("lavoro", suLavoro);
  const tasti = (e) => {
    if (e.target.closest?.("input:not([type=checkbox]), select, textarea, dialog, button") || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === " ") { e.preventDefault(); alterna(false); }
  };
  document.addEventListener("keydown", tasti);
  mostraProposte(s.proposte);
  mostraTempo();
  return { titolo: `Taglia ${s.nome}`, annuncia: (l) => l.tipo === "trova_brani" && l.sorgente_id === id && l.stato === "fatto",
    el: h("div", { class: "pagina taglia" },
      h("div", { class: "capo" }, h("div", { class: "titoli" }, h("a", { class: "sopra", href: `#/progetto/${s.progetto_id}` }, "Torna al progetto"), h("h1", null, s.nome)), h("p", null, tempo(durata))),
      h("section", null, mappa?.el, onda.el, h("div", { class: "barra" }, bSuona, tempoOra, bTratto, h("span", { class: "cresce" }), onda.comandi())),
      h("section", { class: "sezione" }, h("header", null, h("h2", null, "Tratto scelto")), h("div", { class: "dentro" }, h("div", { class: "barra" }, h("label", { class: "spunta" }, "Da", cDa), h("label", { class: "spunta" }, "a", cA), lungo, h("span", { class: "cresce" }), bCrea))),
      h("section", { class: "sezione" }, h("header", null, h("h2", null, "Brani proposti"), testaP), h("div", { class: "dentro" }, lista, fatti))),
    chiudi() { document.removeEventListener("keydown", tasti); lavori.removeEventListener("lavoro", suLavoro); cancelAnimationFrame(giro); suono.pause(); suono.removeAttribute("src"); suono.load(); onda.butta(); mappa?.butta(); } };
}
