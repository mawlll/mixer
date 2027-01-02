import { h, svuota, pulsante, conCura, avvisaErrore, data, numero } from "../dom.js";
import { leggi, crea, lavori, aperto, NOMI_LAVORI, STATI_LAVORI } from "../api.js";

export async function apri() {
  let tutti = await leggi("/lavori?limite=100");
  const progetti = await leggi("/progetti");
  const dentro = h("div", { class: "dentro" }), finiti = h("div", { class: "dentro" });
  const dove = (l) => l.tipo === "converti" ? `#/converti/${l.progetto_id}` : l.tipo === "disco" ? `#/disco/${l.progetto_id}` : l.brano_id ? `#/banco/${l.brano_id}` : l.tipo === "trova_brani" ? `#/taglia/${l.sorgente_id}` : l.progetto_id ? `#/progetto/${l.progetto_id}` : null;
  const quanto = (l) => { const s = l.finito - l.iniziato; return l.iniziato && l.finito ? (s < 90 ? `, ${numero(s, 0)} s` : `, ${numero(s / 60, 1)} min`) : ""; };
  const righe = new Map(), POCHI = 12;
  let tuttiFiniti = false;
  function riga(l) {
    const vivo = aperto(l);
    const el = h("div", { class: "lavoro", dati: { id: l.id } }, h("div", null, h("strong", null, NOMI_LAVORI[l.tipo]), " ", h("span", { class: "segno" }, STATI_LAVORI[l.stato]),
      h("p", { class: "dove" }, [progetti.find((p) => p.id === l.progetto_id)?.nome, vivo && l.messaggio].filter(Boolean).join(". "), vivo ? "" : `, ${data(l.finito ?? l.creato)}${quanto(l)}`)),
    h("div", { class: "azioni" }, l.stato === "in_attesa" && !l.forza && pulsante("Parti comunque", conCura(async () => { await crea(`/lavori/${l.id}/parti`); }), { title: "Non aspetta che si liberi memoria: il computer può rallentare" }),
      vivo && pulsante(l.annulla ? "Mi fermo" : "Annulla", conCura(async () => { await crea(`/lavori/${l.id}/annulla`); }), { disabled: l.annulla }), !vivo && l.stato === "fatto" && dove(l) && h("a", { class: "pulsante", href: dove(l) }, "Apri")),
    vivo && h("progress", { max: 1, value: l.progresso, "aria-label": "Avanzamento" }), l.errore && h("p", { class: "errore" }, l.errore));
    righe.set(l.id, { el, l });
    return el;
  }
  function mostra() {
    righe.clear();
    const vivi = tutti.filter(aperto).sort((x, y) => (y.stato === "in_corso") - (x.stato === "in_corso") || x.id - y.id), chiusi = tutti.filter((l) => !aperto(l));
    svuota(dentro, vivi.length ? vivi.map(riga) : h("p", { class: "vuoto" }, "Nessun lavoro in corso. L'operaio ne fa uno pesante per volta: quelli che lanci si mettono in fila qui."));
    svuota(finiti, chiusi.length ? [chiusi.slice(0, tuttiFiniti ? undefined : POCHI).map(riga), chiusi.length > POCHI && !tuttiFiniti && h("div", { class: "azioni" }, pulsante(`Mostra gli altri ${chiusi.length - POCHI}`, () => { tuttiFiniti = true; mostra(); }))] : h("p", { class: "vuoto" }, "Ancora nessun lavoro finito."));
  }
  const su = ({ detail: l }) => {
    const i = tutti.findIndex((x) => x.id === l.id), r = righe.get(l.id);
    if (i < 0) tutti.unshift(l); else tutti[i] = l;
    // solo l'avanzamento: si aggiorna la riga senza rifare l'elenco (il fuoco resta dov'è)
    if (r && r.l.stato === l.stato && r.l.annulla === l.annulla && r.l.forza === l.forza && r.l.messaggio === l.messaggio) { r.l = l; r.el.querySelector("progress").value = l.progresso; } else mostra();
  };
  const stato = () => leggi("/lavori?limite=100").then((x) => { tutti = x; mostra(); }).catch(avvisaErrore);
  lavori.addEventListener("lavoro", su); lavori.addEventListener("stato", stato);
  mostra();
  return { titolo: "Lavori", el: h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Lavori"))),
    h("section", { class: "sezione" }, h("header", null, h("h2", null, "In corso e in fila")), dentro), h("section", { class: "sezione" }, h("header", null, h("h2", null, "Finiti")), finiti)),
  chiudi() { lavori.removeEventListener("lavoro", su); lavori.removeEventListener("stato", stato); } };
}
