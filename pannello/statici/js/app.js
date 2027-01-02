// Avvio, testata e passaggio fra le pagine (indirizzi #/…).
import { h, svuota, pulsante, icona, finestra, avvisa, avvisaErrore } from "./dom.js";
import { lavori, NOMI_LAVORI, aperto } from "./api.js";
import { cambiaLuce } from "./tela.js";
import { inviiAperti } from "./carica.js";

const PAGINE = [
  [/^$/, "progetti", "Progetti"], [/^progetto\/(\d+)$/, "progetto", "Progetti"], [/^taglia\/(\d+)$/, "taglia", "Progetti"],
  [/^banco\/(\d+)(?:\/(\d+))?$/, "banco", "Progetti"], [/^confronto\/(\d+)$/, "confronto", "Progetti"], [/^disco\/(\d+)$/, "disco", "Progetti"],
  [/^registra(?:\/(\d+))?$/, "registra", "Registra"], [/^converti(?:\/(\d+))?$/, "converti", "Converti"], [/^lavori$/, "lavori", "Lavori"], [/^impostazioni$/, "impostazioni", "Impostazioni"],
];
const main = document.getElementById("contenuto");
let uscita = null;           // la finestra «Modifiche non salvate» aperta: una sola per volta
let pagina = null, indirizzo = null, turno = 0, ignora = false;

// ---------------------------------------------------------------- luce
const ricorda = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { /* memoria del browser chiusa: si va avanti senza */ } return null; };
function luce(b) {
  document.documentElement.dataset.luce = b ? "buia" : "chiara";
  svuota(bottoneLuce, pulsante(b ? "Accendi la luce" : "Abbassa la luce", () => { ricorda("luce", b ? "chiara" : "buia"); luce(!b); }, { icona: b ? "sole" : "luna", solo: true }));
  document.querySelector("meta[name=theme-color]").content = b ? "#090c0a" : "#e0e7e2";      // la barra del telefono segue la testata
  cambiaLuce();
}
const bottoneLuce = h("span");

// ---------------------------------------------------------------- testata
const voci = [["Progetti", "#/"], ["Registra", "#/registra"], ["Converti", "#/converti"], ["Lavori", "#/lavori"], ["Impostazioni", "#/impostazioni"]].map(([t, via]) => h("a", { href: via }, via === "#/impostazioni" && icona("ingranaggio"), h("span", null, t)));
const ora = h("span", { class: "lavori-ora", "aria-live": "off" });
document.getElementById("testata").append(h("span", { class: "marca" }, "Mixer"), h("nav", { class: "gruppo", "aria-label": "Pagine" }, voci), h("span", { class: "spazio" }), ora, bottoneLuce,
  // da internet si entra con nome e parola: serve anche l'uscita
  ...(["127.0.0.1", "localhost"].includes(location.hostname) ? [] : [h("button", { type: "button", class: "pulsante esci", "aria-label": "Esci", su: { click: () => fetch("/esci", { method: "POST" }).finally(() => { location.href = "/"; }) } }, icona("esci"), h("span", null, "Esci"))]));
function mostraLavori() {
  voci[3].classList.toggle("vivo", lavori.collegato && lavori.operaioVivo && lavori.aperti.size > 0);      // su telefono il nome del lavoro non ci sta: resta un punto
  if (!lavori.collegato) { svuota(ora, h("span", { class: "guasto" }, "Collegamento perso, riprovo")); return; }
  const a = [...lavori.aperti.values()], l = a.find((x) => x.stato === "in_corso") ?? a[0];
  if (!lavori.operaioVivo) { svuota(ora, h("span", { class: "guasto", title: "Il container mixaggio_operaio non risponde: i lavori restano in coda" }, "Operaio fermo")); return; }
  if (!l) { svuota(ora); return; }
  svuota(ora, h("a", { href: "#/lavori" }, `${NOMI_LAVORI[l.tipo]}${a.length > 1 ? ` e altri ${a.length - 1}` : ""}`), h("progress", { value: l.progresso, max: 1, "aria-label": "Avanzamento" }), h("span", { class: "conta" }, l.stato === "in_corso" ? `${Math.round(l.progresso * 100)}%` : l.stato === "in_attesa" ? "aspetta" : "in coda"));
}
lavori.addEventListener("stato", mostraLavori);
lavori.addEventListener("lavoro", mostraLavori);
lavori.addEventListener("chiuso", ({ detail: l }) => {
  if (aperto(l) || pagina?.annuncia?.(l)) return;
  if (l.stato === "errore") avvisa(`${NOMI_LAVORI[l.tipo]}: ${l.errore ?? "non riuscita"}`, { tipo: "errore" });
  else if (l.stato === "fatto" && l.tipo !== "analizza_sorgente") {
    if (l.tipo === "converti") { avvisa(`${l.risultato.nome} è pronto`, { tipo: "ok", azione: location.hash.startsWith("#/converti") ? null : { testo: "Apri", fai: () => { location.hash = "#/converti"; } } }); return; }
    if (l.tipo === "disco") { const via = `#/disco/${l.progetto_id}`; avvisa(`${l.risultato.nome} è pronto`, { tipo: "ok", azione: location.hash === via ? null : { testo: "Apri", fai: () => { location.hash = via; } } }); return; }
    const dove = l.tipo === "trova_brani" ? `#/taglia/${l.sorgente_id}` : l.tipo === "automix" ? `#/confronto/${l.brano_id}` : l.brano_id ? `#/banco/${l.brano_id}` : l.tipo === "dividi_canali" ? `#/progetto/${l.progetto_id}` : null;
    avvisa(`${NOMI_LAVORI[l.tipo]}: fatto`, { tipo: "ok", azione: dove && dove !== location.hash ? { testo: "Apri", fai: () => { location.hash = dove; } } : null });
  }
});

// ---------------------------------------------------------------- pagine
/** Con modifiche non salvate si chiede prima di uscire. Vero = si può andare. */
async function lascia() {
  if (!pagina?.sporco?.()) return true;
  const risposta = finestra("Modifiche non salvate", h("p", null, "Il mix è cambiato dall'ultima versione salvata. Se esci adesso, i cambi si perdono."),
    [{ testo: "Butta i cambi", valore: "butta" }, { testo: "Resta qui", valore: null }, { testo: "Salva ed esci", valore: "salva", tipo: "primo" }]);
  const mia = (uscita = [...document.querySelectorAll("dialog[open]")].at(-1)), r = await risposta;
  if (uscita === mia) uscita = null;
  if (r === "butta") { pagina.butta?.(); return true; }
  if (r !== "salva") return false;
  try { return await pagina.salva(); } catch (e) { avvisaErrore(e); return false; }
}
async function vai() {
  if (ignora) { ignora = false; return; }
  const dove = location.hash.replace(/^#\/?/, ""), mio = ++turno;
  if (pagina?.indirizzo) indirizzo = pagina.indirizzo();          // il Banco cambia versione senza ricaricarsi
  uscita?.close();                                               // ha cambiato idea mentre si chiedeva: la domanda vecchia non vale più
  // tornato (col tasto Indietro) alla pagina che è ancora aperta: non si ricarica, o i cambi non salvati andrebbero persi
  if (pagina && indirizzo !== null && (dove === indirizzo || indirizzo.startsWith(`${dove}/`))) return;
  if (indirizzo !== null && dove !== indirizzo && !(await lascia())) {
    if (mio === turno) { ignora = true; location.hash = `#/${indirizzo}`; }
    return;
  }
  if (mio !== turno) return;
  pagina?.chiudi?.(); pagina = null; indirizzo = dove;
  document.querySelector(".menu")?.remove();
  document.body.classList.remove("con-banco");
  const trovata = PAGINE.find(([r]) => r.test(dove));
  for (const v of voci) if (v.textContent === trovata?.[2]) v.setAttribute("aria-current", "page"); else v.removeAttribute("aria-current");
  if (!trovata) { document.title = "Mixer"; svuota(main, h("div", { class: "pagina" }, h("h1", null, "Questa pagina non esiste"), h("a", { href: "#/" }, "Vai ai progetti"))); return; }
  const attesa = setTimeout(() => { if (mio === turno) svuota(main, h("p", { class: "pagina vuoto" }, "Apro la pagina")); }, 250);
  try {
    const modulo = await import(`./pagine/${trovata[1]}.js`);
    const nuova = await modulo.apri(dove.match(trovata[0]).slice(1).map((x) => (x === undefined ? null : Number(x))));
    clearTimeout(attesa);
    if (mio !== turno) { nuova.chiudi?.(); return; }
    pagina = nuova;
    svuota(main, nuova.el);
    document.title = `${nuova.titolo} - Mixer`;
    scrollTo(0, 0);
    main.focus({ preventScroll: true });
    nuova.pronta?.();
  } catch (e) {
    clearTimeout(attesa);
    if (mio !== turno) return;
    if (!e.stato && e.name !== "ErroreApi") console.error(e);
    svuota(main, h("div", { class: "pagina" }, h("h1", null, e.stato === 404 ? "Non c'è più" : "La pagina non si apre"), h("p", null, e.message),
      h("div", { class: "azioni" }, pulsante("Riprova", () => { indirizzo = null; vai(); }), h("a", { href: "#/" }, "Vai ai progetti"))));
  }
}
document.querySelector(".salta").addEventListener("click", (e) => { e.preventDefault(); main.focus(); main.scrollIntoView(); });
addEventListener("hashchange", vai);
addEventListener("beforeunload", (e) => { if (pagina?.sporco?.() || inviiAperti()) e.preventDefault(); });
// un file lasciato cadere fuori posto non deve sostituire la pagina
for (const n of ["dragover", "drop"]) addEventListener(n, (e) => { if (!e.defaultPrevented) e.preventDefault(); });

luce(ricorda("luce") !== "chiara");        // scuro di partenza, come ogni banco e plugin; la scelta fatta resta
lavori.avvia();
vai();
