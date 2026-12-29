// Convertitore: registrazioni scelte → un altro formato, oppure un file per canale. I file pronti si scaricano da qui.
import { h, svuota, pulsante, conCura, avvisa, avvisaErrore, scelta, campo, spunta, tempo, peso, numero, data, quante } from "../dom.js";
import { leggi, crea, lavori, aperto } from "../api.js";
import { accoda } from "../carica.js";

const NOME_PROGETTO = "Da convertire";
const FORMATI = [["mp3", "MP3"], ["m4a", "M4A (AAC)"], ["opus", "Opus"], ["ogg", "OGG Vorbis"], ["flac", "FLAC, senza perdita"], ["wav16", "WAV 16 bit"], ["wav24", "WAV 24 bit"], ["wav32f", "WAV 32 bit float"]];
const CON_PERDITA = ["mp3", "m4a", "opus", "ogg"];
const CANALI = [["come_sono", "Come nell'originale"], ["stereo", "Stereo"], ["mono", "Mono"], ["separati", "Un file per canale"], ["coppie", "Un file ogni due canali"]];
const FREQUENZE = [[0, "Come nell'originale"], [44100, "44,1 kHz"], [48000, "48 kHz"], [96000, "96 kHz"]];
export const quantiCanali = (n) => (n === 1 ? "mono" : n === 2 ? "stereo" : n ? `${n} canali` : "n.d.");

export async function apri([progettoId]) {
  let progetti = await leggi("/progetti"), sorgenti = [], fatti = [], qui = progettoId ?? progetti.find((p) => p.nome === NOME_PROGETTO)?.id ?? progetti[0]?.id ?? null;
  const scelte = new Set(), corpo = h("div", { class: "dentro" }), pronti = h("div", { class: "dentro" }), dove = h("span"), invii = h("div", { class: "invii" }), nomi = new Map();
  let volume = false, turno = 0, chiusa = false;

  const formato = scelta(FORMATI, "mp3", () => opzioni()), qualita = scelta([["alta", "Alta"], ["media", "Media"], ["bassa", "Bassa, file piccolo"]], "alta"), canali = scelta(CANALI, "come_sono", () => opzioni()), freq = scelta(FREQUENZE, 0);
  const cQualita = campo("Qualità", qualita), cFreq = campo("Frequenza", freq), nota = h("p", { class: "aiuto" });
  const vai = pulsante("Converti", conCura(converti), { tipo: "primo" });
  function opzioni() {
    cQualita.hidden = !CON_PERDITA.includes(formato.value); cFreq.hidden = formato.value === "opus";
    nota.textContent = canali.value === "separati" ? "Uno stereo diventa sinistra e destra; un multitraccia un file per ingresso. Arrivano insieme in uno zip."
      : canali.value === "coppie" ? "I canali 1 e 2, 3 e 4 e così via. Arrivano insieme in uno zip." : CON_PERDITA.includes(formato.value) ? "Oltre due canali questi formati escono in stereo." : "";
    vai.disabled = !scelte.size; vai.textContent = scelte.size > 1 ? `Converti ${scelte.size} file` : "Converti";
  }

  async function carica() {
    const mio = ++turno;
    const [s, l] = await Promise.all([qui ? leggi(`/progetti/${qui}/sorgenti`) : [], leggi("/lavori?limite=200")]);
    if (mio !== turno || chiusa) return;
    sorgenti = s; fatti = l.filter((x) => x.tipo === "converti");
    for (const x of s) nomi.set(x.id, x.nome);
    for (const id of scelte) if (!s.some((x) => x.id === id && x.stato === "pronta")) scelte.delete(id);
    for (const x of fatti) if (!nomi.has(x.sorgente_id)) { try { nomi.set(x.sorgente_id, (await leggi(`/sorgenti/${x.sorgente_id}`)).nome); } catch { nomi.set(x.sorgente_id, "registrazione tolta"); } }
    if (mio === turno && !chiusa) mostra();
  }
  function mostra() {
    svuota(dove, progetti.length > 0 && scelta(progetti.map((p) => [p.id, p.nome]), qui, (v) => { qui = Number(v); scelte.clear(); carica().catch(avvisaErrore); }, { "aria-label": "Progetto" }));
    svuota(corpo, sorgenti.length ? h("table", { class: "elenco" }, h("thead", null, h("tr", null, h("th", { class: "stretta" }, ""), h("th", null, "Nome"), h("th", { class: "num" }, "Durata"), h("th", null, "Canali"), h("th", { class: "num" }, "Peso"))),
      h("tbody", null, sorgenti.map((s) => h("tr", null, h("td", { class: "stretta" }, h("input", { type: "checkbox", checked: scelte.has(s.id), disabled: s.stato !== "pronta", "aria-label": `Scegli ${s.nome}`, su: { change: (e) => { if (e.target.checked) scelte.add(s.id); else scelte.delete(s.id); opzioni(); } } })),
        h("td", { class: "nome" }, h("strong", null, s.nome)), h("td", { class: "num", dati: { nome: "Durata" } }, tempo(s.durata_s)), h("td", { class: "altri" }, s.stato === "pronta" ? `${quantiCanali(s.canali)}, ${numero((s.freq ?? 0) / 1000, 1)} kHz` : s.errore ?? "In analisi"), h("td", { class: "num", dati: { nome: "Peso" } }, peso(s.byte))))))
      : h("p", { class: "vuoto" }, "Nessun file qui. Trascinalo nella pagina, oppure scegli un altro progetto."));
    mostraPronti(); opzioni();
  }
  function mostraPronti() {
    svuota(pronti, fatti.length ? fatti.map((l) => h("div", { class: "lavoro", dati: { id: l.id } }, h("div", null, h("strong", null, l.risultato?.nome ?? nomi.get(l.sorgente_id) ?? "Conversione"),
      h("p", { class: "dove" }, aperto(l) ? `${l.messaggio || "In coda"} ${Math.round(l.progresso * 100)}%` : l.stato === "fatto" ? `${peso(l.risultato.byte)}, ${l.risultato.file > 1 ? `${quante(l.risultato.file, "file", "file")} nello zip, ` : ""}${l.risultato.guadagno_db ? `volume ${numero(l.risultato.guadagno_db)} dB, ` : ""}${data(l.finito)}` : l.stato === "annullato" ? "Annullata" : "")),
    h("div", { class: "azioni" }, l.stato === "fatto" && h("a", { class: "pulsante", href: `/api/lavori/${l.id}/scarica`, download: "" }, "Scarica"), aperto(l) && pulsante("Annulla", conCura(() => crea(`/lavori/${l.id}/annulla`)), { disabled: l.annulla })),
    aperto(l) && h("progress", { max: 1, value: l.progresso, "aria-label": "Avanzamento" }), l.errore && h("p", { class: "errore" }, l.errore)))
      : h("p", { class: "vuoto" }, "I file convertiti arrivano qui e restano una settimana."));
  }
  async function converti() {
    const p = { formato: formato.value, qualita: qualita.value, canali: canali.value, freq: Number(freq.value), volume };
    for (const id of scelte) await lavori.accoda("converti", { sorgente_id: id, ...p });
    avvisa(scelte.size > 1 ? `${scelte.size} conversioni in coda` : "Conversione in coda");
    scelte.clear(); await carica();
  }

  // ---------------------------------------------------------------- file nuovi
  const ingresso = h("input", { type: "file", multiple: true, accept: "audio/*,video/*,.wav,.w64,.flac,.aif,.aiff,.caf,.mp3,.m4a,.wma,.ogg,.opus,.ape,.wv,.mp4,.mov,.mkv,.avi", hidden: true, "aria-label": "File da convertire", su: { change: () => { manda([...ingresso.files]).catch(avvisaErrore); ingresso.value = ""; } } });
  async function manda(file) {
    if (!file.length) return;
    let p = progetti.find((x) => x.nome === NOME_PROGETTO);
    if (!p) { p = await crea("/progetti", { nome: NOME_PROGETTO, nota: "File arrivati dal convertitore" }); progetti = await leggi("/progetti"); }
    if (qui !== p.id) { qui = p.id; scelte.clear(); }
    for (const i of accoda(p.id, file)) {
      const testo = h("span", { class: "piccolo" }), barra = h("progress", { max: 1, value: 0, "aria-label": `Invio di ${i.file.name}` });
      const riga = h("div", { class: "invio" }, h("span", { class: "nome" }, i.file.name, " ", testo), pulsante("Annulla invio", () => { i.annulla(); riga.remove(); }, { icona: "chiudi", solo: true, tipo: "piatto" }), barra);
      invii.append(riga);
      i.addEventListener("cambia", () => { barra.value = i.frazione; testo.textContent = i.stato === "errore" ? i.errore : `${peso(i.inviati)} di ${peso(i.file.size)}`; if (i.stato === "finito") { riga.remove(); if (i.sorgente) scelte.add(i.sorgente.id); if (!chiusa) carica().catch(avvisaErrore); } });
    }
    await carica();
  }
  const deposito = h("div", { class: "deposito" }, h("p", null, "Trascina qui file audio o video. Gli originali restano come sono."), h("div", { class: "azioni" }, pulsante("Scegli i file", () => ingresso.click(), { icona: "carica" }), ingresso));
  const pagina = h("div", { class: "pagina" }), conFile = (e) => e.dataTransfer?.types.includes("Files");
  pagina.addEventListener("dragover", (e) => { if (conFile(e)) { e.preventDefault(); deposito.classList.add("sopra"); } });
  pagina.addEventListener("dragleave", (e) => { if (!pagina.contains(e.relatedTarget)) deposito.classList.remove("sopra"); });
  pagina.addEventListener("drop", (e) => { if (conFile(e)) { e.preventDefault(); deposito.classList.remove("sopra"); manda([...e.dataTransfer.files]).catch(avvisaErrore); } });

  const su = ({ detail: l }) => {
    if (l.tipo === "converti") { const i = fatti.findIndex((x) => x.id === l.id); if (i < 0) fatti.unshift(l); else fatti[i] = l; mostraPronti(); }
    else if (l.tipo === "analizza_sorgente" && l.progetto_id === qui && !aperto(l)) carica().then(() => opzioni()).catch(avvisaErrore);
  };
  lavori.addEventListener("lavoro", su);
  pagina.append(h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Converti"))), deposito, invii,
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Registrazioni"), dove), corpo),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "Come")), h("div", { class: "dentro modulo" }, h("div", { class: "riga-campi" }, campo("Formato", formato), cQualita, campo("Canali", canali), cFreq),
      spunta("Volume uniforme: porta tutti i file a −16 LUFS senza schiacciare la dinamica", false, (v) => { volume = v; }), nota, h("div", { class: "azioni" }, vai))),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "File pronti")), pronti));
  await carica();
  return { titolo: "Converti", el: pagina, chiudi() { chiusa = true; lavori.removeEventListener("lavoro", su); } };
}
