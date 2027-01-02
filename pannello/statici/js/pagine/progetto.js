// Un progetto: registrazioni (caricate o copiate dal disco) e brani.
import { h, svuota, pulsante, finestra, chiediTesto, conferma, conCura, menu, avvisa, avvisaErrore, icona, scelta, spunta, campo, tempo, peso, numero, data, quante } from "../dom.js";
import { leggi, crea, cambia, schema, lavori, aperto, NOMI_LAVORI } from "../api.js";
import { accoda, invii } from "../carica.js";
import { modificaDati, cestina } from "./progetti.js";
import { quantiCanali } from "./converti.js";

const RUOLO_DAL_NOME = [[/cass|kick|bd\b/i, "cassa"], [/rull|snare|sd\b/i, "rullante"], [/over|panor|oh\b/i, "panoramici"], [/batt|drum/i, "batteria"], [/bass/i, "basso"],
  [/chit|guit|gtr/i, "chitarra"], [/tast|piano|synth|key/i, "tastiera"], [/cori|coro|back/i, "cori"], [/voc|voice|cant/i, "voce"], [/amb|room/i, "ambiente"]];
const indovina = (nome) => RUOLO_DAL_NOME.find(([r]) => r.test(nome))?.[1] ?? "altro";

export async function apri([id]) {
  const sc = await schema();
  let p = await leggi(`/progetti/${id}`), elencoInvii = null;
  const scelte = new Set();
  const titolo = h("h1"), nota = h("p", { class: "nota" }), corpoS = h("div", { class: "dentro" }), corpoB = h("div", { class: "dentro" }), barraScelte = h("div", { class: "azioni" }), azioniB = h("div", { class: "azioni" });
  const ruoli = Object.entries(sc.ruoli).map(([k, r]) => [k, r.nome]);

  async function carica() { p = await leggi(`/progetti/${id}`); mostra(); }
  // l'avanzamento di un lavoro cambia solo la sua scritta: rifare le tabelle butterebbe fuori il fuoco e i clic a metà
  const testoSorgente = (l) => (l.stato === "in_corso" ? `${l.messaggio || "Analisi"} ${Math.round(l.progresso * 100)}%` : "In coda per l'analisi");
  const testoBrano = (l) => `${NOMI_LAVORI[l.tipo]}: ${l.stato === "in_corso" ? `${Math.round(l.progresso * 100)}%` : l.stato === "in_attesa" ? l.messaggio || "aspetta" : "in coda"}`;
  const visti = new Map();
  let attesa = 0;
  const fraPoco = () => { clearTimeout(attesa); attesa = setTimeout(() => carica().catch(avvisaErrore), 150); };

  // ---------------------------------------------------------------- registrazioni
  function statoSorgente(s) {
    const l = [...lavori.aperti.values()].find((x) => x.sorgente_id === s.id && x.tipo === "analizza_sorgente");
    if (l) return h("span", { class: "piccolo", dati: { lavoro: l.id } }, testoSorgente(l));
    if (s.errore) return h("span", null, h("span", { class: "testo-errore" }, s.errore), " ", pulsante("Riprova", conCura(async () => { await lavori.accoda("analizza_sorgente", { sorgente_id: s.id }); mostra(); }), { tipo: "piatto" }));
    if (s.stato !== "pronta") return h("span", { class: "piccolo" }, "Da analizzare ", pulsante("Analizza", conCura(async () => { await lavori.accoda("analizza_sorgente", { sorgente_id: s.id }); mostra(); }), { tipo: "piatto" }));
    const a = s.analisi ?? {}, gravi = (a.avvisi ?? []).filter((x) => x.livello !== "info");
    return h("button", { type: "button", class: "pulsante piatto", su: { click: () => scheda(s) } },
      gravi.length ? h("span", { class: `segno ${gravi.some((x) => x.livello === "grave") ? "grave" : "attenzione"}` }, quante(gravi.length, "avviso", "avvisi")) : h("span", { class: "segno ok" }, "Buona"));
  }
  function scheda(s) {
    const a = s.analisi ?? {}, voce = (n, v) => h("div", null, h("dt", null, n), h("dd", null, v));
    finestra(s.nome, [
      a.avvisi?.length ? h("ul", null, a.avvisi.map((x) => h("li", { class: x.livello === "grave" ? "testo-errore" : x.livello === "attenzione" ? "testo-attenzione" : "" }, x.testo))) : h("p", null, "Nessun problema trovato."),
      h("dl", { class: "dati" }, voce("Durata", tempo(s.durata_s)), voce("Formato", `${s.codec ?? "n.d."}, ${numero((s.freq ?? 0) / 1000, 1)} kHz, ${quantiCanali(s.canali)}`), voce("Peso", peso(s.byte)),
        voce("Volume percepito", `${numero(a.lufs)} LUFS`), voce("Escursione", `${numero(a.lra)} LU`), voce("Picco vero", `${numero(a.picco_vero_db)} dBTP`), voce("Correlazione stereo", numero(a.correlazione, 2)),
        a.clipping && voce("Tratti tagliati", a.clipping.tratti ? `${a.clipping.tratti}` : "nessuno"),
        a.ronzio && voce("Ronzio di rete", a.ronzio.presente ? `${a.ronzio.freq} Hz, sporge ${numero(a.ronzio.sporgenza_db)} dB` : "assente"),
        a.rumore && voce("Rumore di fondo", `${numero(a.rumore.fondo_db)} dB`)),
    ], undefined, { larga: true });
  }
  function rigaSorgente(s) {
    const sp = h("input", { type: "checkbox", checked: scelte.has(s.id), "aria-label": `Scegli ${s.nome}`, disabled: s.stato !== "pronta", su: { change: (e) => { if (e.target.checked) scelte.add(s.id); else scelte.delete(s.id); mostraScelte(); } } });
    return h("tr", null, h("td", { class: "stretta" }, sp),
      h("td", { class: "nome" }, s.stato === "pronta" ? h("a", { href: `#/taglia/${s.id}` }, s.nome) : h("strong", null, s.nome), " ", s.riferimento && h("span", { class: "segno" }, "Riferimento")),
      h("td", { class: "num", dati: { nome: "Durata" } }, tempo(s.durata_s)), h("td", { class: "num", dati: { nome: "LUFS" } }, numero(s.analisi?.lufs)), h("td", { class: "altri" }, statoSorgente(s)),
      h("td", { class: "fare" }, s.stato === "pronta" && pulsante("Taglia", () => { location.hash = `#/taglia/${s.id}`; }, { icona: "forbici", tipo: "piatto" }), " ", pulsante(`Altro per ${s.nome}`, (e) => menu(e.currentTarget, [
        { testo: "Rinomina", fai: conCura(async () => { const n = await chiediTesto("Rinomina", "Nome", s.nome); if (n) { await cambia(`/sorgenti/${s.id}`, { nome: n }); await carica(); } }) },
        { testo: s.riferimento ? "Non usare più come riferimento" : "Usa come riferimento di suono", spento: s.stato !== "pronta", fai: conCura(async () => { await cambia(`/sorgenti/${s.id}`, { riferimento: !s.riferimento }); await carica(); }) },
        { testo: "Dividi i canali", spento: s.stato !== "pronta" || s.canali < 2, fai: conCura(() => dividi(s)) },
        { testo: "Converti", spento: s.stato !== "pronta", fai: () => { location.hash = `#/converti/${id}`; } },
        { testo: "Brano dall'inizio alla fine", spento: s.stato !== "pronta" || s.durata_s > sc.limiti.durata_max_brano_s, fai: conCura(async () => { const n = await chiediTesto("Nuovo brano", "Nome del brano", s.nome.replace(/\.[^.]+$/, ""), "Crea"); if (n) { await crea(`/progetti/${id}/brani`, { nome: n, ritagli: [{ sorgente_id: s.id, da: 0, a: null, ruolo: "mix_stereo" }] }); await carica(); } }) },
        null,
        { testo: "Sposta nel cestino", pericolo: true, fai: conCura(async () => { if (await conferma("Sposta nel cestino", `«${s.nome}» va nel cestino. L'originale sul disco e i brani già creati restano.`, "Sposta nel cestino", "pericolo")) { scelte.delete(s.id); await cestina(`/sorgenti/${s.id}`, `«${s.nome}» è nel cestino`, carica); } }) },
      ]), { icona: "altro", solo: true, tipo: "piatto" })));
  }
  function mostraScelte() {
    const s = p.sorgenti.filter((x) => scelte.has(x.id));
    svuota(barraScelte, s.length > 0 && [h("span", null, quante(s.length, "scelta", "scelte")), pulsante("Crea un brano multitraccia", conCura(() => multitraccia(s)), { disabled: s.length < 2 }),
      pulsante("Togli la scelta", () => { scelte.clear(); mostra(); }, { tipo: "piatto" })]);
  }
  async function dividi(s) {
    const come = scelta([["separati", s.canali === 2 ? "Sinistra e destra" : "Una registrazione per canale"], ...(s.canali > 2 ? [["coppie", "Una ogni due canali, stereo"]] : [])], "separati");
    await finestra("Dividi i canali", [h("p", null, `«${s.nome}» ha ${s.canali} canali. Ognuno diventa una registrazione a sé, senza perdita; quella di partenza resta. Poi spuntale tutte e crea un brano multitraccia.`), campo("Come", come)],
      [{ testo: "Annulla", valore: null }, { testo: "Dividi", tipo: "primo", valore: true, controlla: async () => { await lavori.accoda("dividi_canali", { sorgente_id: s.id, modo: come.value }); avvisa("Divisione in coda"); } }]);
  }
  async function multitraccia(s) {
    const nome = h("input", { type: "text", maxlength: 120, value: p.nome, autofocus: true }), scelti = s.map((x) => scelta(ruoli, indovina(x.nome), null));
    let allinea = false;
    const r = await finestra("Brano multitraccia", [h("p", null, "Ogni registrazione diventa una traccia del brano. Scegli che cosa contiene ognuna."), campo("Nome del brano", nome),
      ...s.map((x, i) => campo(x.nome, scelti[i])), spunta("Vengono da registratori diversi: allineale fra loro", false, (v) => { allinea = v; })],
    [{ testo: "Annulla", valore: null }, { testo: "Crea il brano", tipo: "primo", valore: true, controlla: async () => {
      if (!nome.value.trim()) throw new Error("Scrivi un nome");
      await crea(`/progetti/${id}/brani`, { nome: nome.value.trim(), multitraccia: s.map((x, i) => ({ sorgente_id: x.id, ruolo: scelti[i].value })), allinea });
    } }], { larga: true });
    if (r) { scelte.clear(); await carica(); avvisa("Preparo il brano: fra poco si apre nel Banco"); }
  }

  // ---------------------------------------------------------------- brani
  function rigaBrano(b) {
    const l = [...lavori.aperti.values()].find((x) => x.brano_id === b.id);
    const stato = l ? h("span", { dati: { lavoro: l.id } }, testoBrano(l)) : b.stato === "errore" ? b.errore ?? "Non riuscito" : b.stato === "in_preparazione" ? "In preparazione" : `${quante(b.n_tracce, "traccia", "tracce")}, ${quante(b.n_versioni, "versione", "versioni")}`;
    const pronto = b.stato === "pronto";
    return h("tr", null, h("td", { class: "nome" }, pronto ? h("a", { href: `#/banco/${b.id}` }, b.nome) : h("strong", null, b.nome), b.nota && h("div", { class: "piccolo" }, b.nota)),
      h("td", { class: "num", dati: { nome: "Durata" } }, tempo(b.durata_s)), h("td", { class: `altri ${b.stato === "errore" ? "testo-errore" : ""}` }, stato), h("td", { class: "altri" }, data(b.aggiornato)),
      h("td", { class: "fare" }, pronto && [pulsante("Banco", () => { location.hash = `#/banco/${b.id}`; }), " ", pulsante("Confronto", () => { location.hash = `#/confronto/${b.id}`; }), " "], pulsante(`Altro per ${b.nome}`, (e) => menu(e.currentTarget, [
        { testo: "Mix automatico", spento: !pronto, fai: conCura(async () => { await (await import("../lavorazioni.js")).automix(b, p.sorgenti); }) },
        { testo: "Nome e nota", fai: conCura(async () => { const d = await modificaDati("Brano", b); if (d) { await cambia(`/brani/${b.id}`, d); await carica(); } }) }, null,
        { testo: "Sposta nel cestino", pericolo: true, fai: conCura(async () => { if (await conferma("Sposta nel cestino", `«${b.nome}» va nel cestino con tracce, versioni e file prodotti.`, "Sposta nel cestino", "pericolo")) await cestina(`/brani/${b.id}`, `«${b.nome}» è nel cestino`, carica); }) },
      ]), { icona: "altro", solo: true, tipo: "piatto" })));
  }

  // ---------------------------------------------------------------- arrivo dei file
  const ingresso = h("input", { type: "file", multiple: true, accept: "audio/*,video/*,.wav,.flac,.aif,.aiff,.mp3,.m4a,.wma,.ogg,.opus,.mp4,.mov,.mkv,.avi,.wmv,.mts", hidden: true, "aria-label": "File da caricare",
    su: { change: () => { manda(ingresso.files); ingresso.value = ""; } } });
  function manda(file) { if (!file.length) return; for (const i of accoda(id, file)) segui(i); mostraInvii(); }
  function segui(i) { i.addEventListener("cambia", passo); }
  function passo(e) {
    if (e.target.stato === "finito") fraPoco();
    if (e.target.stato === "invio") aggiornaInvio(e.target); else mostraInvii();
  }
  const righe = new Map();
  const quanto = (i) => ({ attesa: "In coda", invio: `${peso(i.inviati)} di ${peso(i.file.size)}`, pausa: `In pausa a ${peso(i.inviati)}`, errore: i.errore, annullato: "Annullato", finito: "Arrivato" })[i.stato];
  function aggiornaInvio(i) { const r = righe.get(i); if (r?.stato !== i.stato) { mostraInvii(); return; } r.testo.textContent = quanto(i); r.barra.value = i.frazione; }
  function mostraInvii() {
    righe.clear();
    svuota(elencoInvii, (invii.get(id) ?? []).filter((i) => i.stato !== "annullato").map((i) => {
      const testo = h("span", { class: i.stato === "errore" ? "piccolo testo-errore" : "piccolo" }, quanto(i)), barra = h("progress", { max: 1, value: i.frazione, "aria-label": `Invio di ${i.file.name}` });
      righe.set(i, { testo, barra, stato: i.stato });
      return h("div", { class: "invio" }, h("span", { class: "nome" }, i.file.name, " ", testo), h("span", { class: "gruppo" },
        i.stato === "invio" ? pulsante("Pausa", () => i.pausa(), { tipo: "piatto" }) : (i.stato === "pausa" || (i.stato === "errore" && !i.definitivo)) && pulsante("Riprendi", () => i.parti(), { tipo: "piatto" }),
        pulsante("Annulla invio", () => { i.annulla(); mostraInvii(); }, { icona: "chiudi", solo: true, tipo: "piatto" })), barra);
    }));
  }
  elencoInvii = h("div", { class: "invii" });
  for (const i of invii.get(id) ?? []) segui(i);
  const deposito = h("div", { class: "deposito" }, h("p", null, "Trascina qui i file, oppure prendili dal disco delle registrazioni. Gli originali non si toccano mai: si lavora su copie."),
    h("div", { class: "azioni" }, pulsante("Sfoglia il disco", conCura(sfoglia), { icona: "cartella" }), pulsante("Carica dal computer", () => ingresso.click(), { icona: "carica" }), ingresso));
  const pagina = h("div", { class: "pagina" });
  let sopra = 0;
  const conFile = (e) => e.dataTransfer?.types.includes("Files");
  pagina.addEventListener("dragenter", (e) => { if (conFile(e)) { sopra++; deposito.classList.add("sopra"); } });
  pagina.addEventListener("dragleave", (e) => { if (conFile(e) && --sopra <= 0) { sopra = 0; deposito.classList.remove("sopra"); } });
  pagina.addEventListener("dragover", (e) => { if (conFile(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
  pagina.addEventListener("drop", (e) => { if (conFile(e)) { e.preventDefault(); sopra = 0; deposito.classList.remove("sopra"); manda(e.dataTransfer.files); } });

  async function sfoglia() {
    const presi = new Map(), lista = h("div", { class: "sfoglia" }), via = h("nav", { class: "briciole", "aria-label": "Cartella" }), conto = h("p", { class: "piccolo" });
    const conta = () => { conto.textContent = presi.size ? `${quante(presi.size, "file scelto", "file scelti")}, ${peso([...presi.values()].reduce((a, b) => a + b, 0))} da copiare` : "Nessun file scelto"; };
    async function entra(dir) {
      svuota(lista, h("p", { class: "vuoto" }, "Leggo la cartella: il disco può metterci qualche secondo"));
      let c;
      try { c = await leggi(`/sorgenti-disco?dir=${encodeURIComponent(dir)}`); } catch (e) { svuota(lista, h("p", { class: "errore" }, e.message), pulsante("Riprova", () => entra(dir))); return; }
      const pezzi = c.dir ? c.dir.split("/") : [];
      svuota(via, pulsante("Registrazioni", () => entra(""), { tipo: "piatto" }), pezzi.map((x, i) => ["/", pulsante(x, () => entra(pezzi.slice(0, i + 1).join("/")), { tipo: "piatto" })]));
      svuota(lista, c.sopra !== null && h("button", { type: "button", su: { click: () => entra(c.sopra) } }, icona("indietro"), h("span", { class: "nome" }, "Cartella sopra")),
        c.cartelle.map((x) => h("button", { type: "button", su: { click: () => entra(x.percorso) } }, icona("cartella"), h("span", { class: "nome" }, x.nome))),
        c.file.map((x) => h("label", null, h("input", { type: "checkbox", checked: presi.has(x.percorso), su: { change: (e) => { if (e.target.checked) presi.set(x.percorso, x.byte); else presi.delete(x.percorso); conta(); } } }),
          h("span", { class: "nome" }, x.nome), h("span", { class: "piccolo" }, x.tipo === "video" ? "video, " : "", peso(x.byte)))),
        !c.cartelle.length && !c.file.length && h("p", { class: "vuoto" }, dir ? "Qui non ci sono file audio o video" : "La cartella delle registrazioni è vuota: forse il disco non è collegato. Collegalo e riavvia il programma (vedi LEGGIMI)"), c.troncato && h("p", { class: "piccolo" }, "Cartella molto grande: non si vede tutta"));
      lista.scrollTop = 0;
    }
    conta(); entra("");
    const fatto = await finestra("Prendi dal disco", [via, lista, conto], [{ testo: "Annulla", valore: null }, { testo: "Copia nel progetto", tipo: "primo", valore: true, controlla: async () => {
      if (!presi.size) throw new Error("Scegli almeno un file");
      await crea(`/progetti/${id}/importa`, { percorsi: [...presi.keys()] });
    } }], { larga: true });
    if (fatto) await carica();
  }

  // ---------------------------------------------------------------- insieme
  const testaS = h("thead", null, h("tr", null, h("th", { class: "stretta" }, ""), h("th", null, "Nome"), h("th", { class: "num" }, "Durata"), h("th", { class: "num" }, "LUFS"), h("th", null, "Stato"), h("th", null, "")));
  const comandi = () => [...pagina.querySelectorAll("a, button, input")], chi = (x) => x.getAttribute("aria-label") || x.textContent || x.type;
  /** Rifà le tabelle lasciando il fuoco sullo stesso comando. */
  function mostra() {
    const f = pagina.contains(document.activeElement) ? document.activeElement : null, k = f && chi(f), n = f ? comandi().filter((x) => chi(x) === k).indexOf(f) : -1;
    ridisegna();
    if (f && !f.isConnected) comandi().filter((x) => chi(x) === k)[Math.max(0, n)]?.focus({ preventScroll: true });
  }
  function ridisegna() {
    titolo.textContent = p.nome; nota.textContent = p.nota; nota.hidden = !p.nota;
    svuota(azioniB, p.brani.some((b) => b.stato === "pronto" && b.n_versioni) && pulsante("Prepara il disco", () => { location.hash = `#/disco/${id}`; }));
    svuota(corpoB, p.brani.length ? h("table", { class: "elenco" }, h("thead", null, h("tr", null, ["Nome", "Durata", "Stato", "Aggiornato", ""].map((x) => h("th", { class: x === "Durata" ? "num" : "" }, x)))), h("tbody", null, p.brani.map(rigaBrano)))
      : h("p", { class: "vuoto" }, "Un brano nasce da un pezzo di registrazione. Apri una registrazione con Taglia, segna inizio e fine e crealo da lì."));
    svuota(corpoS, deposito, elencoInvii, barraScelte, p.sorgenti.length > 0 && h("table", { class: "elenco" }, testaS, h("tbody", null, p.sorgenti.map(rigaSorgente))));
    mostraScelte(); mostraInvii();
  }
  const suLavoro = ({ detail: l }) => { if (l.progetto_id !== id) return; if (!aperto(l)) { visti.delete(l.id); fraPoco(); return; }
    const scritta = pagina.querySelector(`[data-lavoro="${l.id}"]`), uguale = visti.get(l.id) === l.stato;
    visti.set(l.id, l.stato);
    if (uguale && scritta) scritta.textContent = l.tipo === "analizza_sorgente" ? testoSorgente(l) : testoBrano(l); else if (!uguale) mostra();
  };
  lavori.addEventListener("lavoro", suLavoro);
  pagina.append(h("div", { class: "capo" }, h("div", { class: "titoli" }, titolo, nota), pulsante("Nome e nota", conCura(async () => { const d = await modificaDati("Progetto", p); if (d) { await cambia(`/progetti/${id}`, d); await carica(); } }))),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Brani"), azioniB), corpoB), h("section", { class: "sezione" }, h("header", null, h("h2", null, "Registrazioni")), corpoS));
  mostra();
  return { titolo: p.nome, el: pagina, chiudi() { lavori.removeEventListener("lavoro", suLavoro); clearTimeout(attesa); for (const i of invii.get(id) ?? []) i.removeEventListener("cambia", passo); } };
}
