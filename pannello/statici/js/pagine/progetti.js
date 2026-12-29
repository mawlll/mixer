import { h, svuota, pulsante, chiediTesto, conferma, conCura, data, quante, menu, avvisa, finestra, campo } from "../dom.js";
import { leggi, crea, cambia, togli } from "../api.js";

/** Nome e nota di un progetto o di un brano. */
export function modificaDati(titolo, o) {
  const nome = h("input", { type: "text", value: o.nome, maxlength: 120 }), nota = h("textarea", { rows: 4, value: o.nota ?? "", maxlength: 2000 });
  return finestra(titolo, [campo("Nome", nome), campo("Nota", nota)], [{ testo: "Annulla", valore: null },
    { testo: "Salva", tipo: "primo", valore: () => ({ nome: nome.value.trim(), nota: nota.value }), controlla: () => { if (!nome.value.trim()) throw new Error("Scrivi un nome"); } }]);
}

/** Mette nel cestino e offre subito il ritorno. */
export async function cestina(via, testo, poi) {
  const voce = await togli(via);
  avvisa(testo, { azione: { testo: "Rimetti a posto", fai: conCura(async () => { await crea(`/cestino/${voce.id}/ripristina`); poi(); }) } });
  poi();
}

export async function apri() {
  const lista = h("ul", { class: "elenco-progetti" });
  const nuovo = conCura(async () => {
    const nome = await chiediTesto("Nuovo progetto", "Nome del gruppo o del lavoro", "", "Crea");
    if (nome) location.hash = `#/progetto/${(await crea("/progetti", { nome })).id}`;
  });
  async function carica() {
    const p = await leggi("/progetti");
    svuota(lista, p.length ? p.map((x) => h("li", null,
      h("div", null, h("a", { href: `#/progetto/${x.id}` }, x.nome), x.nota && h("p", null, x.nota)),
      h("p", { class: "quanti" }, `${quante(x.n_sorgenti, "registrazione", "registrazioni")}, ${quante(x.n_brani, "brano", "brani")}, aggiornato ${data(x.aggiornato)}`),
      pulsante(`Altro per ${x.nome}`, (e) => menu(e.currentTarget, [
        { testo: "Nome e nota", fai: conCura(async () => { const d = await modificaDati("Progetto", x); if (d) { await cambia(`/progetti/${x.id}`, d); await carica(); } }) },
        null,
        { testo: "Sposta nel cestino", pericolo: true, fai: conCura(async () => { if (await conferma("Sposta nel cestino", `«${x.nome}» va nel cestino con tutte le sue registrazioni e i suoi brani. Si può rimettere a posto da Impostazioni.`, "Sposta nel cestino", "pericolo")) await cestina(`/progetti/${x.id}`, `«${x.nome}» è nel cestino`, carica); }) },
      ]), { icona: "altro", solo: true, tipo: "piatto" })))
      : h("li", null, h("p", { class: "vuoto" }, "Un progetto raccoglie le registrazioni e i brani di un gruppo. Creane uno, poi porta dentro i file dal disco o trascinandoli.")));
  }
  await carica();
  return { titolo: "Progetti", el: h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Progetti")), pulsante("Nuovo progetto", nuovo, { icona: "piu", tipo: "primo" })), lista) };
}
