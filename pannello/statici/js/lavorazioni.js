// Finestre delle lavorazioni automatiche: mix automatico, separazione, pulizia, sottrazione, esportazione.
import { h, finestra, campo, scelta, spunta, avvisa, leggiTempo, tempo } from "./dom.js";
import { lavori, schema, sorgentiDi } from "./api.js";

export const STILI = { naturale: ["Naturale", "rispetta la registrazione, interviene poco"], calda: ["Calda", "più corpo e nastro, alti morbidi"], moderna: ["Moderna", "più presenza, più compatta"] };
export const FORMATI = { wav24: "WAV 24 bit, 48 kHz", wav16: "WAV 16 bit, 48 kHz", cd: "WAV 16 bit, 44,1 kHz, per CD", flac: "FLAC senza perdita", mp3: "MP3 320 kbit/s", tracce_zip: "Tracce trattate, una per file (zip)" };
const annulla = { testo: "Annulla", valore: null };

export async function automix(brano, sorgenti) {
  sorgenti ??= await sorgentiDi(brano.progetto_id);
  const rif = sorgenti.filter((s) => s.riferimento && s.stato === "pronta"), stili = new Set(Object.keys(STILI));
  const r = scelta([["", "Nessuno"], ...rif.map((s) => [s.id, s.nome])], rif[0]?.id ?? "");
  let gusto = true;
  return finestra("Mix automatico", [h("p", null, `Preparo un mix di «${brano.nome}» per ogni stile scelto, spiegando ogni scelta. Le versioni che hai già restano.`),
    h("fieldset", { class: "modulo" }, h("legend", null, "Stili"), Object.entries(STILI).map(([k, [n, d]]) => spunta(`${n}: ${d}`, true, (v) => { if (v) stili.add(k); else stili.delete(k); }))),
    campo("Suono da imitare", r, rif.length ? null : "Segna una registrazione come riferimento dalla pagina del progetto, per esempio un vostro master in studio."),
    spunta("Tieni conto del mio gusto", true, (v) => { gusto = v; })],
  [annulla, { testo: "Prepara i mix", tipo: "primo", valore: true, controlla: async () => {
    if (!stili.size) throw new Error("Scegli almeno uno stile");
    await lavori.accoda("automix", { brano_id: brano.id, stili: Object.keys(STILI).filter((k) => stili.has(k)), riferimento_id: r.value ? Number(r.value) : null, usa_gusto: gusto });
    avvisa("Mix automatico in coda");
  } }]);
}

export function separa(t) {
  const parti = scelta([["4", "4: voce, batteria, basso, altro"], ["6", "6: anche chitarra e tastiera, meno precise"]], "4"), q = scelta([["normale", "Normale"], ["alta", "Alta, molto più lenta"]], "normale");
  return finestra("Separa le parti", [h("p", null, `Da «${t.nome}» nascono tracce nuove, mute finché non decidi di usarle. La traccia di partenza resta.`), campo("Parti", parti), campo("Qualità", q),
    h("p", { class: "aiuto" }, "Serve molta memoria: se il computer è carico il lavoro aspetta, e dalla pagina Lavori puoi farlo partire comunque.")],
  [annulla, { testo: "Separa", tipo: "primo", valore: true, controlla: async () => { await lavori.accoda("separa", { traccia_id: t.id, parti: Number(parti.value), qualita: q.value }); avvisa("Separazione in coda"); } }]);
}

export async function pulisci(t, inizio = null) {
  const campi = (await schema()).lavori.pulisci.campi, d = campi.rumore.campi.riduzione_db;
  const v = { declip: false, clic: false, ronzio: false, rumore: false };
  const freq = scelta([["50", "50 Hz (Europa)"], ["60", "60 Hz"]], "50"), metodo = scelta([["spettrale", "Per la musica"], ["voce", "Per la sola voce"]], "spettrale");
  const rid = h("input", { type: "number", min: d.min, max: d.max, step: 1, value: d.predefinito }), da = h("input", { type: "text", class: "tempo", value: inizio ? tempo(inizio[0], true) : "" }), a = h("input", { type: "text", class: "tempo", value: inizio ? tempo(inizio[1], true) : "" });
  const quando = (testo) => { if (!testo.trim()) return null; const x = leggiTempo(testo); if (Number.isNaN(x)) throw new Error(`Non capisco il tempo «${testo}»: scrivi per esempio 1:23,5`); return x; };
  const dRumore = h("div", { class: "riga-campi", hidden: true }, campo("Metodo", metodo), campo("Riduzione massima, dB", rid), campo("Solo rumore da", da), campo("a", a)), dRonzio = h("div", { hidden: true }, campo("Frequenza della rete", freq));
  return finestra("Pulisci", [h("p", null, `La pulizia lavora su una copia di «${t.nome}», che arriva come traccia nuova e muta.`),
    spunta("Ricostruisci i picchi tagliati", false, (x) => { v.declip = x; }), spunta("Togli i clic", false, (x) => { v.clic = x; }),
    spunta("Togli il ronzio di rete", false, (x) => { v.ronzio = x; dRonzio.hidden = !x; }), dRonzio,
    spunta("Abbassa il rumore di fondo", false, (x) => { v.rumore = x; dRumore.hidden = !x; }), dRumore,
    h("p", { class: "aiuto" }, "Per il rumore, se c'è un tratto senza musica indicane inizio e fine: il risultato è migliore. Vuoto = lo cerca da solo.")],
  [annulla, { testo: "Pulisci", tipo: "primo", valore: true, controlla: async () => {
    await lavori.accoda("pulisci", { traccia_id: t.id, declip: v.declip, clic: v.clic, ronzio: { attivo: v.ronzio, freq: Number(freq.value) },
      rumore: { attivo: v.rumore, metodo: metodo.value, riduzione_db: Number(rid.value), profilo_da: v.rumore ? quando(da.value) : null, profilo_a: v.rumore ? quando(a.value) : null } });
    avvisa("Pulizia in coda");
  } }], { larga: true });
}

export function dividiStereo(t) {
  return finestra("Dividi sinistra e destra", [h("p", null, `Da «${t.nome}» nascono due tracce mono, mute finché non decidi di usarle. La traccia di partenza resta: quando accendi le due nuove, mettila muta.`),
    h("p", { class: "aiuto" }, "Per riavere lo stesso suono di prima, metti il pan delle due tutto a sinistra e tutto a destra.")],
  [annulla, { testo: "Dividi", tipo: "primo", valore: true, controlla: async () => { await lavori.accoda("dividi_stereo", { traccia_id: t.id }); avvisa("Divisione in coda"); } }]);
}

export function sottrai(tracce, prima) {
  const voci = tracce.map((t) => [t.id, t.nome]), completo = scelta(voci, prima.id), strumentale = scelta(voci, tracce.find((t) => t.id !== prima.id)?.id);
  return finestra("Ricava la voce per sottrazione", [h("p", null, "Dal mix completo si toglie la base strumentale: resta la voce. Funziona solo se la base è proprio la stessa esecuzione e lo stesso mix; alla fine c'è scritto quanto il risultato è credibile."),
    campo("Mix completo", completo), campo("Base strumentale", strumentale)],
  [annulla, { testo: "Sottrai", tipo: "primo", valore: true, controlla: async () => { await lavori.accoda("sottrai", { completo_id: Number(completo.value), strumentale_id: Number(strumentale.value) }); avvisa("Sottrazione in coda"); } }]);
}

export function esporta(versione) {
  const f = scelta(Object.entries(FORMATI), "wav24");
  return finestra("Esporta", [h("p", null, `«${versione.nome}» diventa un file da scaricare. Lo trovi fra i file della versione appena è pronto.`), campo("Formato", f)],
    [annulla, { testo: "Esporta", tipo: "primo", valore: true, controlla: async () => { await lavori.accoda("esporta", { versione_id: versione.id, formato: f.value }); avvisa("Esportazione in coda"); } }]);
}
