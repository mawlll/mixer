// Modo semplice: comandi a parole che muovono parametri veri. Ogni comando dice esattamente che cosa ha toccato.
import { limita, numero, valoreTesto } from "./dom.js";

const freq = (f) => valoreTesto(f, { unita: "Hz" });
const segno = (v) => `${v > 0 ? "+" : ""}${numero(v)} dB`;

/** Attrezzi di un comando: raccolgono i cambi e le frasi. */
class Mossa {
  frasi = [];
  constructor(leggi, scrivi, tracce) { this.leggi = leggi; this.scrivi = scrivi; this.tracce = tracce; }
  /** Tracce di quei ruoli che si sentono. */
  di(...ruoli) { return this.tracce.filter((t) => ruoli.includes(t.ruolo) && !this.leggi(["tracce", t.id]).mute); }
  volume(tracce, db) {
    for (const t of tracce) { const via = ["tracce", t.id, "gain_db"], v = limita(this.leggi(via) + db, -59, 24); this.scrivi(via, v); this.frasi.push(`${t.nome}: volume a ${segno(v)}`); }
  }
  banda(via, chi, tipo, f, db, q = 1) {
    const eq = this.leggi([...via, "eq"]), i = eq.findIndex((b) => b.tipo === tipo && b.attivo && Math.abs(Math.log2(b.freq / f)) < 0.5);
    if (i < 0 && eq.length >= 8) throw new Error(`L'equalizzatore di ${chi} ha già 8 bande: togline una`);
    const v = limita((i < 0 ? 0 : eq[i].gain_db) + db, -18, 18);
    if (i < 0) this.scrivi([...via, "eq"], [...eq, { attivo: true, tipo, freq: f, gain_db: v, q }]);
    else this.scrivi([...via, "eq", i, "gain_db"], v);
    this.frasi.push(`${chi}: ${segno(v)} a ${freq(i < 0 ? f : eq[i].freq)}`);
  }
}
const parte = (nome, ruoli, parole) => ({ nome, ruoli, meno: "Più piano", piu: "Più forte", parole,
  fai(m, d) { const t = m.di(...ruoli); if (!t.length) throw new Error(`Non c'è una traccia di ${nome.toLowerCase()} che suoni. Se il brano è una registrazione unica, prima separa le parti.`); m.volume(t, d); } });
/** Dove agisce una qualità: sulle tracce nominate, altrimenti sul master. */
const dove = (su) => (su ? su.map((t) => [["tracce", t.id], t.nome]) : [[["master"], "Master"]]);

export const COMANDI = [
  { nome: "Voce", ruoli: ["voce"], meno: "Più indietro", piu: "Più avanti", parole: /\bvoc[ei]\b|cantant/, fai(m, d) {
    const t = m.di("voce");
    if (t.length) { m.volume(t, d); return; }
    const s = m.di("mix_stereo");
    if (!s.length) throw new Error("Non c'è una traccia di voce che suoni");
    for (const x of s) m.banda(["tracce", x.id], x.nome, "campana", 2500, d, 0.7);
    m.frasi.push("La voce è mescolata al resto: ho mosso solo la zona dove si capiscono le parole. Per comandarla davvero, separa le parti.");
  } },
  parte("Batteria", ["batteria", "cassa", "rullante", "panoramici"], /batteri|tambur/),
  parte("Basso", ["basso"], /(?<!(?:più|meno|troppo|è) )\bbasso\b/),
  parte("Chitarre", ["chitarra"], /chitarr/),
  parte("Tastiere", ["tastiera"], /tastier|\bpiano ?forte|synth/),
  parte("Cori", ["cori"], /\bcor[io]\b/),
  { nome: "Bassi", meno: "Meno", piu: "Più", parole: /\bbassi\b|\bfondo\b|rimbomb/, contro: null, fai(m, d, su) { for (const [v, n] of dove(su)) m.banda(v, n, "scaffale_basso", 100, d); } },
  { nome: "Calore", meno: "Più chiaro", piu: "Più caldo", parole: /\bcald|calor|\bchiar|\bcup[oaie]|fredd/, contro: /\bchiar|fredd/, fai(m, d, su) { for (const [v, n] of dove(su)) { m.banda(v, n, "campana", 250, 0.7 * d, 0.7); m.banda(v, n, "scaffale_alto", 9000, -0.7 * d); } } },
  { nome: "Aria", meno: "Meno", piu: "Più", parole: /\baria\b|arios|brillan|\bacut|\balti\b|\bscur/, contro: /\bscur/, fai(m, d, su) { for (const [v, n] of dove(su)) m.banda(v, n, "scaffale_alto", 11000, d); } },
  { nome: "Asprezza", meno: "Meno", piu: "Più", parole: /\baspr|fastidi|taglient|\bdolc|morbid/, contro: /\bdolc|morbid/, fai(m, d, su) { for (const [v, n] of dove(su)) m.banda(v, n, "campana", 3200, d, 1); } },
  { nome: "Spazio", meno: "Più asciutto", piu: "Più spazio", parole: /spazi|riverber|ambient|asciutt|\bsecc[oahi]/, contro: /asciutt|\bsecc[oahi]/, fai(m, d, su) {
    const t = su ?? m.di("voce", "cori", "rullante", "panoramici", "batteria", "chitarra", "tastiera", "altro", "mix_stereo");
    if (!t.length) throw new Error("Nessuna traccia a cui dare spazio");
    if (d > 0 && !m.leggi(["riverbero", "attivo"])) m.scrivi(["riverbero", "attivo"], true);
    for (const x of t) {
      const via = ["tracce", x.id, "mandate", "riverbero_db"], ora = m.leggi(via), v = d > 0 ? (ora <= -60 ? (x.ruolo === "voce" ? -20 : -24) : Math.min(6, ora + 2 * d)) : ora + 2 * d < -40 ? -60 : ora + 2 * d;
      if (v !== ora) { m.scrivi(via, v); m.frasi.push(`${x.nome}: riverbero ${v <= -60 ? "spento" : `a ${segno(v)}`}`); }
    }
  } },
  { nome: "Compattezza", meno: "Più aperto", piu: "Più compatto", parole: /compatt|compress|dinamic|\bapert[oaie]|respir/, contro: /apert|dinamic|respir/, fai(m, d, su) { for (const [b, n] of dove(su)) {
    const via = [...b, "compressore"], c = m.leggi(via);
    if (!c.attivo) { if (d < 0) throw new Error(`Compressore già spento: ${n}`); m.scrivi(via, { ...c, attivo: true, soglia_db: -18, rapporto: 1.8, attacco_ms: 30, rilascio_ms: 200 }); m.frasi.push(`${n}: compressore acceso, soglia \u221218 dB, rapporto 1,8:1`); continue; }
    const v = c.soglia_db - 2 * d;
    if (v > -6) { m.scrivi([...via, "attivo"], false); m.frasi.push(`${n}: compressore spento`); } else { m.scrivi([...via, "soglia_db"], Math.max(-60, v)); m.frasi.push(`${n}: soglia del compressore a ${segno(v)}`); }
  } } },
  { nome: "Grinta", meno: "Più pulito", piu: "Più grinta", parole: /grint|satur|sporc|pulit|nastro/, contro: /pulit/, fai(m, d, su) { for (const [b, n] of dove(su)) {
    const via = [...b, "saturazione"], s = m.leggi(via);
    if (!s.attivo) { if (d < 0) throw new Error(`Saturazione già spenta: ${n}. Per togliere rumore usa «Lavorazioni», «Pulisci»`); m.scrivi(via, { ...s, attivo: true, tipo: "nastro", drive_db: 3, mix: 0.4 }); m.frasi.push(`${n}: nastro acceso, spinta 3 dB`); continue; }
    const v = s.drive_db + 1.5 * d;
    if (v < 1) { m.scrivi([...via, "attivo"], false); m.frasi.push(`${n}: saturazione spenta`); } else { m.scrivi([...via, "drive_db"], Math.min(24, v)); m.frasi.push(`${n}: spinta a ${segno(Math.min(24, v))}`); }
  } } },
  { nome: "Larghezza", meno: "Più stretto", piu: "Più largo", parole: /larg|strett|apertura/, contro: /strett/, fai(m, d, su) {
    const t = su?.filter((x) => x.canali !== 1);
    if (su && !t.length) throw new Error("È in mono: non si può allargare. Usa la posizione (pan)");
    for (const [b, n] of dove(t)) { const via = [...b, "larghezza"], v = limita(Math.round((m.leggi(via) + 0.1 * d) * 100) / 100, 0, 2); m.scrivi(via, v); m.frasi.push(`${n}: larghezza ${Math.round(v * 100)}%`); }
  } },
];

/** Esegue un comando come UN passo di annulla. Torna le frasi. */
export function esegui(comando, d, stato, tracce) {
  let frasi = [];
  stato.insieme(`${comando.nome}: ${(d > 0 ? comando.piu : comando.meno).toLowerCase()}`, (scrivi, leggi) => { const m = new Mossa(leggi, scrivi, tracce); comando.fai(m, d); frasi = m.frasi; });
  return frasi;
}
// Parole che in una frase sul volume non aggiungono altro. Se ne resta una fuori da qui, la frase chiede qualcosa che
// non sappiamo fare («voce più cattiva»): meglio dirlo che muovere il volume a caso.
const NOTE = new Set(("il lo la i gli le l un uno una di del dello della dei degli delle dell a al allo alla ai alle all in nel nella con e è sono sta su sul sulla sui sulle da per che c ci mi me si " +
  "po poco poca molto molta tanto tanta appena leggermente più meno troppo troppa troppi troppe piano forte forti alto alta alti alte basso bassa bassi basse avanti davanti indietro dietro sopra sotto fuori presente presenti " +
  "vicino vicina vicini lontano lontana lontani volume livello db vorrei voglio rendi fai porta tira tieni metti dai dà rispetto resto tutto").split(" "));
const VERBI = /^(alza|aument|aggiung|abbass|riduc|cala|togli|leva)/;

/** «voce più avanti», «meno bassi», «più riverbero sulla voce» -> {comando, d}; null se non si capisce o si chiedono due cose. */
export function capisci(testo) {
  let t = ` ${testo.toLowerCase().normalize("NFC").replace(/\bpiu(?:'|’)?(?=\s|$)/g, "più").replace(/[^\p{L}\p{N}]+/gu, " ").trim()} `;
  if (/ (non|né|ma) /.test(t)) return null;
  const parti = COMANDI.filter((c) => c.ruoli).map((c) => ({ c, m: t.match(c.parole) })).filter((x) => x.m).sort((x, y) => x.m.index - y.m.index);
  if (!parti.length && / (più|meno|troppo) basso /.test(t)) parti.push({ c: COMANDI.find((c) => c.nome === "Basso"), m: t.match(/basso/) });
  // due parti: va bene «voce sopra la batteria» (si muove la prima), non «voce e batteria»
  if (parti.length > 1 && !/ (di|del|dello|della|dei|degli|delle|sopra|sotto|rispetto|sul|sulla|sui|sulle) /.test(t.slice(parti[0].m.index, parti[1].m.index))) return null;
  const p = parti[0];
  let giu = false;
  // «voce più bassa», «cori più alti»: dopo una parte è il volume, non le basse o le alte frequenze
  if (p) t = t.replace(/(?<! con| ha| hanno) (più|meno|troppo) (bass|alt)[oaie](?= )/g, (tutto, quanto, che, i) => { if (i < p.m.index) return tutto; if (che === "bass") giu = true; return ` ${quanto} `; });
  const resto = parti.reduce((x, { c }) => x.replace(c.parole, " "), t), q = COMANDI.filter((c) => !c.ruoli && c.parole.test(resto));
  if (q.length > 1 || (!p && !q.length)) return null;
  const pocoTroppo = / tropp[oaie] poc[oahi]+ /.test(t);
  const meno = !pocoTroppo && / (meno|senza|tropp[oaie]) | (abbass|togli|riduc|cala|leva)/.test(t), piu = pocoTroppo || / (più|dai|dà|metti) | (alza|aument|aggiung)/.test(t);
  if (meno && piu) return null;
  const contro = q.length ? !!q[0].contro?.test(resto) : giu || / piano |dietro| sott[oa] |lontan/.test(resto);
  if (!meno && !piu && !contro && !(p && !q.length && /avanti| sopra /.test(resto))) return null;
  if (!q.length && resto.trim().split(/\s+/).some((x) => x && !NOTE.has(x) && !VERBI.test(x))) return null;
  const d = (meno ? -1 : 1) * (contro ? -1 : 1) * (pocoTroppo ? 1 : / (molto|tanto|molta|tanta) /.test(t) ? 2 : / (poco|po|poca|appena) |leggerm/.test(t) ? 0.5 : 1);
  if (!q.length) return { comando: p.c, d };
  if (!p) return { comando: q[0], d };
  return { d, comando: { ...q[0], nome: `${q[0].nome}, ${p.c.nome.toLowerCase()}`, fai(m, k) {
    const su = m.di(...p.c.ruoli);
    if (!su.length) throw new Error(`Non c'è una traccia di ${p.c.nome.toLowerCase()} che suoni. Se il brano è una registrazione unica, prima separa le parti.`);
    q[0].fai(m, k, su);
  } } };
}
