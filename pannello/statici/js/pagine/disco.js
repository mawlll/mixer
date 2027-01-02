// Il disco di un progetto: ordine dei brani, pause, livelli. Esce uno zip: immagine per CD col suo CUE, o un file per brano.
import { h, svuota, pulsante, conCura, avvisaErrore, scelta, campo, tempo, peso, numero, data, quante } from "../dom.js";
import { leggi, crea, manda, lavori, aperto } from "../api.js";

const FORMATI = [["cd", "CD: un file WAV unico e il suo CUE"], ["wav16_44", "Un WAV per brano, 16 bit 44,1 kHz"], ["wav24", "Un WAV per brano, 24 bit 48 kHz"], ["flac", "Un FLAC per brano"], ["mp3", "Un MP3 per brano"]];
const TENUTI_S = 7 * 86400;          // come GIORNI_CONVERTITI in comune/archivio.py

export async function apri([id]) {
  const p = await leggi(`/progetti/${id}`), brani = p.brani.filter((b) => b.stato === "pronto" && b.n_versioni), versioni = new Map();
  await Promise.all(brani.map(async (b) => versioni.set(b.id, await leggi(`/brani/${b.id}/versioni`))));
  const branoDi = (v) => brani.find((b) => versioni.get(b.id).some((x) => x.id === v));
  const buona = (b) => { const v = versioni.get(b.id); return (v.find((x) => x.preferita) ?? v.at(-1)).id; };
  const s = p.scaletta ?? { titolo: p.nome, artista: "", formato: "cd", livelli: "come_sono", brani: brani.toReversed().map((b) => ({ versione_id: buona(b), pausa_s: 2, guadagno_db: 0 })) };
  const spariti = s.brani.filter((x) => !branoDi(x.versione_id)).length;
  s.brani = s.brani.filter((x) => branoDi(x.versione_id));
  let fatti = (await leggi(`/lavori?tipo=disco&progetto=${id}&limite=50`)), attesa = 0, chiusa = false, inSospeso = false;

  const corpo = h("div", { class: "dentro" }), pronti = h("div", { class: "dentro" }), totale = h("p", { class: "aiuto" }), aiuto = h("p", { class: "aiuto" });
  async function salva() { clearTimeout(attesa); if (!inSospeso || !s.brani.length || !s.titolo.trim()) return; inSospeso = false; await manda(`/progetti/${id}/scaletta`, s); }
  const cambiato = () => { inSospeso = true; clearTimeout(attesa); attesa = setTimeout(() => salva().catch(avvisaErrore), 600); conti(); };
  const testo = (chiave, altri) => h("input", { type: "text", maxlength: 120, value: s[chiave], ...altri, su: { input: (e) => { s[chiave] = e.target.value; cambiato(); } } });
  const cifra = (x, chiave, nome, altri) => h("input", { type: "number", value: x[chiave], "aria-label": nome, ...altri, su: { change: (e) => {
    const v = e.target.valueAsNumber; x[chiave] = Number.isFinite(v) ? Math.round(Math.min(altri.max, Math.max(altri.min, v)) * 10) / 10 : altri.vuoto; e.target.value = x[chiave]; cambiato(); } } });
  const vai = pulsante("Crea il disco", conCura(async () => { await salva(); const l = await lavori.accoda("disco", { progetto_id: id, ...s }); if (l && !fatti.some((x) => x.id === l.id)) fatti.unshift(l); mostraPronti(); }), { tipo: "primo" });

  const inizi = new Map();
  /** Dove comincia ogni brano e quanto dura tutto: come farà il motore, pause dal secondo brano in poi. */
  function conti() {
    const cd = s.formato === "cd";
    let t = 0;
    s.brani.forEach((x, i) => { if (i && cd) t += x.pausa_s; const el = inizi.get(x); if (el) el.textContent = cd ? tempo(t) : tempo(branoDi(x.versione_id).durata_s); t += branoDi(x.versione_id).durata_s; });
    totale.textContent = s.brani.length ? `${quante(s.brani.length, "brano", "brani")}, ${tempo(t)} in tutto.` : "";
    totale.classList.toggle("testo-attenzione", cd && t > 4800);
    if (cd && t > 4800) totale.textContent += " Un CD tiene 80 minuti: qualcosa va tolto.";
    aiuto.textContent = cd ? "Nello zip ci sono disco.wav e disco.cue: il programma per masterizzare apre il CUE e fa il CD, con pause e titoli a posto." : "Le pause valgono solo per il CD: qui ogni brano è un file a sé, numerato nell'ordine.";
    const colonna = cd ? "Inizio" : "Durata", testa = corpo.querySelector("th:nth-child(6)");
    if (testa) testa.textContent = colonna;
    for (const c of inizi.values()) c.parentElement.dataset.nome = colonna;
    for (const c of corpo.querySelectorAll("input.pausa")) c.disabled = !cd || c.dataset.primo === "si";
    vai.disabled = !s.brani.length || !s.titolo.trim();
  }
  function sposta(i, di) { const [x] = s.brani.splice(i, 1); s.brani.splice(i + di, 0, x); mostra(); cambiato(); corpo.querySelectorAll("tbody tr")[i + di]?.querySelector(di < 0 ? ".su:not(:disabled), .giu" : ".giu:not(:disabled), .su")?.focus(); }
  function riga(x, i) {
    const b = branoDi(x.versione_id), inizio = h("span"), freccia = (testoF, di, classe, ferma) => { const el = pulsante(testoF, () => sposta(i, di), { icona: classe, solo: true, tipo: "piatto", disabled: ferma }); el.classList.add(classe); return el; };
    inizi.set(x, inizio);
    return h("tr", null, h("td", { class: "stretta num" }, `${i + 1}`), h("td", { class: "nome" }, h("a", { href: `#/banco/${b.id}` }, b.nome)),
      h("td", { class: "altri" }, scelta(versioni.get(b.id).map((v) => [v.id, `${v.nome}${v.preferita ? ", preferita" : ""}`]), x.versione_id, (v) => { x.versione_id = Number(v); cambiato(); }, { "aria-label": `Versione di ${b.nome}` })),
      h("td", { class: "num", dati: { nome: "Pausa prima, s" } }, cifra(x, "pausa_s", `Secondi di pausa prima di ${b.nome}`, { class: "pausa", min: 0, max: 30, step: 0.5, vuoto: 2, dati: { primo: i ? "no" : "si" } })),
      h("td", { class: "num", dati: { nome: "Livello, dB" } }, cifra(x, "guadagno_db", `Livello di ${b.nome} in decibel`, { min: -12, max: 0, step: 0.5, vuoto: 0 })),
      h("td", { class: "num", dati: { nome: "Inizio" } }, inizio),
      h("td", { class: "fare" }, freccia(`Sposta su ${b.nome}`, -1, "su", i === 0), freccia(`Sposta giù ${b.nome}`, 1, "giu", i === s.brani.length - 1),
        pulsante(`Togli ${b.nome} dal disco`, () => { s.brani.splice(i, 1); mostra(); cambiato(); }, { icona: "chiudi", solo: true, tipo: "piatto" })));
  }
  function mostra() {
    inizi.clear();
    const fuori = brani.filter((b) => !s.brani.some((x) => branoDi(x.versione_id) === b));
    svuota(corpo, s.brani.length ? h("table", { class: "elenco scaletta" }, h("thead", null, h("tr", null, ["", "Brano", "Versione", "Pausa prima, s", "Livello, dB", "Inizio", ""].map((t, i) => h("th", { class: i > 2 && i < 6 ? "num" : "" }, t)))), h("tbody", null, s.brani.map(riga)))
      : h("p", { class: "vuoto" }, brani.length ? "Nessun brano nel disco." : "Nessun brano di questo progetto ha un mix salvato: fai un mix, poi torna qui."),
    totale, fuori.length > 0 && h("div", { class: "azioni" }, scelta([["", "Aggiungi un brano"], ...fuori.map((b) => [b.id, b.nome])], "", (v) => { const b = brani.find((x) => x.id === Number(v)); if (b) { s.brani.push({ versione_id: buona(b), pausa_s: 2, guadagno_db: 0 }); mostra(); cambiato(); } }, { "aria-label": "Aggiungi un brano" })));
    conti();
  }
  const scaduto = (l) => l.stato === "fatto" && Date.now() / 1000 - l.finito > TENUTI_S;
  function mostraPronti() {
    svuota(pronti, fatti.length ? fatti.map((l) => h("div", { class: "lavoro", dati: { id: l.id } }, h("div", null, h("strong", null, l.risultato?.nome ?? l.parametri.titolo),
      h("p", { class: "dove" }, aperto(l) ? `${l.messaggio || "In coda"} ${Math.round(l.progresso * 100)}%` : l.stato === "fatto" ? `${quante(l.risultato.file, "brano", "brani")}, ${tempo(l.risultato.durata_s)}, ${peso(l.risultato.byte)}, ${data(l.finito)}${scaduto(l) ? ". Il file non c'è più: rifallo" : ""}` : l.stato === "annullato" ? "Annullato" : "Non riuscito"),
      l.risultato?.avvisi.map((a) => h("p", { class: `piccolo ${a.livello === "attenzione" ? "testo-attenzione" : ""}` }, a.testo)),
      l.risultato && h("details", { class: "piccolo" }, h("summary", null, "Volume dei brani"), h("ol", null, l.risultato.brani.map((b) => h("li", null, `${b.titolo}: ${numero(b.lufs)} LUFS${b.guadagno_db ? `, ${numero(b.guadagno_db)} dB` : ""}`))))),
    h("div", { class: "azioni" }, l.stato === "fatto" && !scaduto(l) && h("a", { class: "pulsante", href: `/api/lavori/${l.id}/scarica`, download: "" }, "Scarica"), aperto(l) && pulsante("Annulla", conCura(() => crea(`/lavori/${l.id}/annulla`)), { disabled: l.annulla })),
    aperto(l) && h("progress", { max: 1, value: l.progresso, "aria-label": "Avanzamento" }), l.errore && h("p", { class: "errore" }, l.errore)))
      : h("p", { class: "vuoto" }, "I dischi pronti arrivano qui e restano una settimana."));
  }
  const su = ({ detail: l }) => { if (l.tipo !== "disco" || l.progetto_id !== id || chiusa) return; const i = fatti.findIndex((x) => x.id === l.id); if (i < 0) fatti.unshift(l); else fatti[i] = l; mostraPronti(); };
  lavori.addEventListener("lavoro", su);
  mostra(); mostraPronti();
  const el = h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Disco"), h("p", { class: "nota" }, h("a", { href: `#/progetto/${id}` }, p.nome)))),
    spariti > 0 && h("p", { class: "testo-attenzione" }, `${quante(spariti, "brano non c'è", "brani non ci sono")} più: la versione scelta è stata cancellata. Aggiungi di nuovo quello che manca.`),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Scaletta")), corpo),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Come")), h("div", { class: "dentro modulo" }, h("div", { class: "riga-campi" }, campo("Titolo", testo("titolo", { required: true })), campo("Artista", testo("artista")),
      campo("Formato", scelta(FORMATI, s.formato, (v) => { s.formato = v; cambiato(); })), campo("Volume fra i brani", scelta([["come_sono", "Come nei mix"], ["pari", "Tutti come il più piano"]], s.livelli, (v) => { s.livelli = v; cambiato(); }))), aiuto, h("div", { class: "azioni" }, vai))),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Dischi pronti")), pronti));
  return { titolo: `Disco, ${p.nome}`, el, chiudi() { chiusa = true; lavori.removeEventListener("lavoro", su); salva().catch(avvisaErrore); } };
}
