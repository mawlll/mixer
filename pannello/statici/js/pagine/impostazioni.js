import { h, svuota, pulsante, campo, conferma, conCura, avvisa, peso, numero, data, quante } from "../dom.js";
import { leggi, crea, togli, schema } from "../api.js";
import { SCORCIATOIE } from "../scorciatoie.js";

const MISURE = { volume_db: "Volume", bassi_db: "Bassi", medi_db: "Medi", alti_db: "Alti", riverbero_db: "Riverbero", eco_db: "Eco", larghezza: "Larghezza" };
const TIPI = { progetto: "Progetto", sorgente: "Registrazione", brano: "Brano", traccia: "Traccia", versione: "Versione", resa: "File prodotto" };

export async function apri() {
  const sc = await schema(), zone = { gusto: h("div", { class: "dentro" }), spazio: h("div", { class: "dentro" }), cestino: h("div", { class: "dentro" }), copie: h("div", { class: "dentro" }), accesso: h("div", { class: "dentro" }) }, versione = h("p", { class: "piccolo" }), azG = h("div", { class: "azioni" }), azC = h("div", { class: "azioni" });
  async function gusto() {
    const g = Object.entries(await leggi("/gusto")).flatMap(([r, m]) => Object.entries(m).map(([k, v]) => [r, k, v]));
    svuota(azG, g.length > 0 && pulsante("Dimentica tutto", conCura(async () => { if (await conferma("Dimentica il gusto", "Il mix automatico torna alle sue regole di partenza. Le versioni salvate restano.", "Dimentica", "pericolo")) { await togli("/gusto"); await gusto(); avvisa("Gusto azzerato"); } })));
    svuota(zone.gusto, h("p", { class: "piccolo" }, "Quando ritocchi un mix automatico, o ne preferisci uno, si annota di quanto. Il prossimo mix automatico ne tiene conto, con prudenza: più volte fai la stessa scelta, più conta."),
      g.length ? h("table", { class: "elenco" }, h("thead", null, h("tr", null, h("th", null, "Che cosa"), h("th", null, "Misura"), h("th", { class: "num" }, "Applico"), h("th", { class: "num" }, "Tuo ritocco tipico"), h("th", { class: "num" }, "Volte"))),
        h("tbody", null, g.map(([r, k, v]) => h("tr", null, h("td", { class: "nome" }, sc.ruoli[r]?.nome ?? "Master"), h("td", { class: "altri" }, MISURE[k] ?? k), ...[["Applico", v.valore], ["Ritocco tipico", v.mediana]].map(([n, x]) => h("td", { class: "num", dati: { nome: n } }, `${x > 0 ? "+" : ""}${numero(x, k === "larghezza" ? 2 : 1)} ${v.unita}`)), h("td", { class: "num", dati: { nome: "Volte" } }, String(v.osservazioni)))))) : h("p", { class: "vuoto" }, "Ancora niente da ricordare."));
  }
  async function spazio() {
    const [s, p, invii] = await Promise.all([leggi("/spazio"), leggi("/progetti"), leggi("/caricamenti")]), usato = s.disco.totale - s.disco.libero;
    versione.textContent = `Mixer ${s.versione}`;
    const nostri = Object.values(s.progetti).reduce((a, x) => a + x, 0) + s.cestino + s.caricamenti + s.lavori + s.convertiti + s.copie, voce = (n, v) => h("div", null, h("dt", null, n), h("dd", null, v));
    svuota(zone.spazio, h("div", { class: "spazio-disco", role: "img", "aria-label": `Disco: ${peso(s.disco.libero)} liberi su ${peso(s.disco.totale)}` }, h("span", { stile: { "--p": Math.max(0, usato - nostri) / s.disco.totale, background: "var(--testo3)" } }), h("span", { stile: { "--p": nostri / s.disco.totale, background: "var(--accento)" } })),
      h("dl", { class: "dati" }, voce("Liberi", peso(s.disco.libero)), voce("Studio, in verde", peso(nostri)), voce("Cestino", peso(s.cestino)), voce("Invii a metà", peso(s.caricamenti)), voce("Lavori in corso", peso(s.lavori)), voce("File pronti", peso(s.convertiti)), voce("Copie di sicurezza", peso(s.copie))),
      invii.length > 0 && [h("p", { class: "piccolo" }, "Invii a metà: per riprenderne uno, riscegli lo stesso file nella pagina del progetto. Fermi da tre giorni si tolgono da soli."),
        h("table", { class: "elenco" }, h("tbody", null, invii.map((u) => h("tr", null, h("td", { class: "nome" }, h("strong", null, u.nome)), h("td", { class: "altri" }, h("a", { href: `#/progetto/${u.progetto_id}` }, u.progetto)), h("td", { class: "num" }, `${peso(u.ricevuti)} di ${peso(u.totale)}`),
          h("td", { class: "fare" }, pulsante(`Togli l'invio di ${u.nome}`, conCura(async () => { if (await conferma("Togli l'invio a metà", `Si butta la parte già arrivata di «${u.nome}». Il file sul tuo computer resta.`, "Togli", "pericolo")) { await togli(`/caricamenti/${u.id}`); await spazio(); } }), { icona: "cestino", solo: true, tipo: "piatto" }))))))],
      p.length > 0 && h("table", { class: "elenco" }, h("tbody", null, p.map((x) => [x, s.progetti[x.id] ?? 0]).sort((x, y) => y[1] - x[1]).map(([x, b]) => h("tr", null, h("td", { class: "nome" }, h("a", { href: `#/progetto/${x.id}` }, x.nome)), h("td", { class: "num" }, peso(b)))))));
  }
  async function cestino() {
    const c = await leggi("/cestino"), tot = c.reduce((a, x) => a + x.byte, 0), poi = async () => { await Promise.all([cestino(), spazio()]); };
    svuota(azC, c.length > 0 && pulsante("Svuota il cestino", conCura(async () => { if (await conferma("Svuota il cestino", `Si cancellano per sempre ${quante(c.length, "elemento", "elementi")}, ${peso(tot)}. Non si può tornare indietro. Gli originali sul disco delle registrazioni non c'entrano e restano.`, "Cancella per sempre", "pericolo")) { const r = await togli("/cestino?conferma=si"); avvisa(`Liberati ${peso(r.byte)}`); await poi(); } }), { icona: "cestino" }));
    svuota(zone.cestino, c.length ? h("table", { class: "elenco" }, h("tbody", null, c.map((x) => h("tr", null, h("td", { class: "nome" }, h("strong", null, x.nome)), h("td", { class: "altri" }, TIPI[x.tipo]), h("td", { class: "num" }, peso(x.byte)), h("td", { class: "altri" }, data(x.creato)),
      h("td", { class: "fare" }, pulsante("Rimetti a posto", conCura(async () => { await crea(`/cestino/${x.id}/ripristina`); avvisa(`«${x.nome}» è tornato al suo posto`); await poi(); })), " ", pulsante(`Cancella «${x.nome}» per sempre`, conCura(async () => { if (await conferma("Cancella per sempre", `«${x.nome}» si cancella e non si può recuperare.`, "Cancella per sempre", "pericolo")) { await togli(`/cestino/${x.id}?conferma=si`); await poi(); } }), { icona: "cestino", solo: true, tipo: "piatto" })))))) : h("p", { class: "vuoto" }, "Il cestino è vuoto. Quello che togli dai progetti finisce qui e si può rimettere a posto."));
  }
  async function copie() {
    const s = await leggi("/copie"), i = s.intera, voce = (n, v) => h("div", null, h("dt", null, n), h("dd", null, v));
    svuota(zone.copie, h("p", { class: "piccolo" }, "Ogni giorno si copia da sola la parte che non si può rifare: progetti, versioni, mix e gusto. Le copie stanno nella cartella dell'audio, sotto _copie. Per rimetterne una vedi LEGGIMI."),
      s.errore && h("p", { class: "errore" }, `L'ultima copia non è riuscita: ${s.errore}`),
      h("dl", { class: "dati" }, voce("Ultima", s.copie.length ? data(s.copie[0].quando) : "nessuna"), voce("Conservate", `${s.copie.length}`), voce("Audio su un altro disco", !s.altro_disco ? "no" : i?.quando ? `${data(i.quando)}, ${quante(i.file, "file", "file")}, ${peso(i.byte)}` : "in attesa della prima")),
      i?.errore && h("p", { class: "errore" }, `La copia dell'audio non è riuscita: ${i.errore}`),
      !s.altro_disco && h("p", { class: "piccolo" }, "L'audio non è copiato. Per copiarlo ogni giorno su un altro disco si imposta MIXAGGIO_COPIE_HOST nel file .env."),
      h("div", { class: "azioni" }, pulsante("Fai una copia adesso", conCura(async () => { await crea("/copie"); avvisa("Copia fatta"); await copie(); }))));
  }
  async function accesso() {
    const a = await leggi("/accesso"), qui = ["127.0.0.1", "localhost"].includes(location.hostname), link = a.sito && h("a", { href: `https://${a.sito}`, target: "_blank", rel: "noopener" }, a.sito);
    if (!a.sito) { svuota(zone.accesso, h("p", { class: "piccolo" }, "Lo studio risponde solo su questo computer.")); return; }
    if (!qui) { svuota(zone.accesso, h("p", { class: "piccolo" }, `Sei entrato come ${a.nome}. Nome e password si cambiano solo dal computer dello studio.`)); return; }
    const nome = h("input", { type: "text", maxlength: 60, autocomplete: "username", value: a.nome ?? "admin", required: true }), uno = h("input", { type: "password", maxlength: 200, minlength: 12, autocomplete: "new-password", required: true }), due = h("input", { type: "password", maxlength: 200, autocomplete: "new-password", required: true });
    svuota(zone.accesso, h("p", { class: "piccolo" }, a.nome ? ["Si entra da ", link, ` col nome ${a.nome}. Cambiando la password escono tutti i dispositivi.`] : ["Manca la password: da ", link, " non entra nessuno finché non la scegli qui."]),
      h("form", { class: "modulo", su: { submit: conCura(async (e) => { e.preventDefault(); if (uno.value !== due.value) throw new Error("Le due password sono diverse"); await crea("/accesso", { nome: nome.value.trim(), password: uno.value }); avvisa("Password salvata: adesso si entra da internet", { tipo: "ok" }); await accesso(); }) } },
        h("div", { class: "riga-campi" }, campo("Nome", nome), campo("Password nuova, almeno 12 caratteri", uno), campo("Ancora la password", due)),
        h("div", { class: "azioni" }, h("button", { type: "submit", class: "pulsante primo" }, a.nome ? "Cambia la password" : "Imposta la password"),
          a.nome && pulsante("Chiudi l'accesso da internet", conCura(async () => { if (await conferma("Chiudi l'accesso da internet", "Escono tutti i dispositivi e non entra più nessuno finché non scegli un'altra password. Su questo computer non cambia niente.", "Chiudi", "pericolo")) { await togli("/accesso"); await accesso(); } })))));
  }
  await Promise.all([gusto(), spazio(), cestino(), copie(), accesso()]);
  const sezione = (t, z, az) => h("section", { class: "sezione" }, h("header", null, h("h2", null, t), az), z);
  return { titolo: "Impostazioni", el: h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Impostazioni"))), sezione("Accesso da internet", zone.accesso), sezione("Il mio gusto", zone.gusto, azG), sezione("Copie di sicurezza", zone.copie), sezione("Spazio", zone.spazio), sezione("Cestino", zone.cestino, azC),
    sezione("Scorciatoie del Banco", h("div", { class: "dentro" }, h("ul", { class: "scorciatoie" }, SCORCIATOIE.map(([k, t]) => h("li", null, h("kbd", null, k), h("span", null, t)))))), versione) };
}
