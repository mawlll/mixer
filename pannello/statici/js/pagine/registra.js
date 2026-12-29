// Registra dalle schede audio. Il browser non le tocca: parla col pannello, e il pannello col ponte acceso sul computer.
import { h, svuota, pulsante, conCura, avvisa, avvisaErrore, scelta, campo, tempo, numero, limita, quante } from "../dom.js";
import { leggi, crea } from "../api.js";

const IN_CODA = { prova: "Apro la scheda", registra: "Apro la scheda", ferma: "Fermo", aggiorna: "Cerco le schede", rimanda: "Mando" };
const kHz = (f) => `${numero(f / 1000, f % 1000 ? 1 : 0)} kHz`;
const TETTO = 4 * 1024 ** 3;          // oltre, lo studio non accetta il file (BYTE_MAX_SORGENTE)
const durata = (min) => min < 120 ? `${Math.floor(min)} min` : `${Math.floor(min / 60)} h ${Math.floor(min % 60)} min`;
const ricorda = (k, v) => { try { if (v === undefined) return JSON.parse(localStorage.getItem(`registra.${k}`)); localStorage.setItem(`registra.${k}`, JSON.stringify(v)); } catch { /* memoria del browser chiusa */ } return null; };

export async function apri([progettoId]) {
  const progetti = await leggi("/progetti");
  let chiusa = false, orologio = null, s = null, firma = "", chi = ricorda("scheda"), freq = 48000, uscita = null, resa = null, progetto = progettoId ?? progetti[0]?.id ?? null, errore = null, fatto = null, invio = 1;
  const scelti = new Set(ricorda("canali") ?? [1]), picco = [], barre = new Map();
  const corpo = h("div", { class: "registra" }), dove = h("div", { class: "dentro modulo" }), ingressi = h("div", { class: "ingressi" }), comandi = h("div", { class: "azioni" }), nota = h("p", { class: "aiuto", role: "status" }), ora = h("span", { class: "ora-presa" }, "0:00,0"), spazio = h("p", { class: "aiuto spazio" }), buchi = h("p", { class: "aiuto buchi testo-attenzione" });
  const nome = h("input", { type: "text", maxlength: 110, value: `Presa ${new Date().toLocaleDateString("it-IT").replaceAll("/", "-")}`, "aria-label": "Nome della registrazione" }), base = h("span");

  const schede = () => (s?.stato?.schede ?? []).filter((x) => x.ingressi), scheda = () => schede().find((x) => `${x.modo} ${x.nome}` === chi) ?? schede()[0];
  const manda = async (azione, altro = {}) => { await crea("/ponte", { azione, ...altro }); await giro(); };
  const scelte = () => ({ scheda: scheda().id, freq, canali: [...scelti].filter((c) => c <= scheda().ingressi).sort((a, b) => a - b) });

  async function mixPronti() {
    const mio = progetto, voci = [[0, "Niente"]];
    if (mio) for (const b of await leggi(`/progetti/${mio}/brani`)) for (const v of await leggi(`/brani/${b.id}/versioni`)) for (const r of v.rese.filter((x) => x.ascolto)) voci.push([r.id, `${b.nome}, ${v.nome}`]);
    if (mio !== progetto || chiusa) return;
    if (!voci.some(([id]) => id === resa)) resa = null;
    svuota(base, campo("Ascolta mentre registri", scelta(voci, resa ?? 0, (v) => { resa = Number(v) || null; disegna(); })));
  }
  function disegna() {
    const d = scheda(), p = s?.stato?.presa, registra = p?.registra;
    if (!s?.vivo) {
      svuota(corpo, h("div", { class: "vuoto" }, s?.casa === false ? h("p", null, "Le schede audio si usano solo dal computer dello studio: da internet nessuno può accendere i microfoni.")
        : [h("p", null, "Il ponte per le schede audio è spento. È un piccolo programma da avviare su questo computer: apre le schede audio, il browser no."), h("p", null, `Apri ${/Win/.test(navigator.platform) ? "PowerShell" : "il terminale"} nella cartella del programma e lancia:`), h("pre", { class: "comando" }, /Win/.test(navigator.platform) ? "powershell -ExecutionPolicy Bypass -File ponte\\installa.ps1" : "sh ponte/installa.sh"), h("p", { class: "piccolo" }, "Questa pagina se ne accorge da sola.")]));
      return;
    }
    if (!d) { svuota(corpo, h("p", { class: "vuoto" }, "Nessuna scheda con ingressi. Collegala e premi «Aggiorna»."), pulsante("Aggiorna", conCura(() => manda("aggiorna")))); return; }
    if (!d.freq.includes(freq)) freq = d.freq.includes(48000) ? 48000 : d.freq_propria;
    const uscite = s.stato.schede.filter((x) => x.uscite >= 1 && x.modo === d.modo && (d.modo !== "ASIO" || x.id === d.id));
    if (!uscite.some((x) => x.id === uscita)) uscita = uscite[0]?.id ?? null;
    const fermo = { disabled: Boolean(p) };
    svuota(dove, h("div", { class: "riga-campi" }, campo("Scheda", scelta(schede().map((x) => [`${x.modo} ${x.nome}`, `${x.nome} (${x.modo})`]), `${d.modo} ${d.nome}`, (v) => { chi = v; ricorda("scheda", v); disegna(); }, fermo)),
      campo("Frequenza", scelta((d.freq.length ? d.freq : [d.freq_propria]).map((f) => [f, kHz(f)]), freq, (v) => { freq = Number(v); muovi(); }, { disabled: Boolean(p || resa) })),
      campo("Progetto", scelta(progetti.map((x) => [x.id, x.nome]), progetto, (v) => { const era = resa; progetto = Number(v); mixPronti().then(() => { if (resa !== era) disegna(); }).catch(avvisaErrore); }, fermo)), campo("Nome", nome)),
    h("div", { class: "riga-campi" }, base, resa && uscite.length > 1 && campo("Cuffie", scelta(uscite.map((x) => [x.id, x.nome]), uscita, (v) => { uscita = Number(v); }, fermo))),
    resa && h("p", { class: "aiuto" }, "Usa le cuffie. La frequenza è quella del mix; il ritardo dichiarato dalla scheda si toglie da solo."));
    nome.disabled = Boolean(p); barre.clear();
    svuota(ingressi, Array.from({ length: d.ingressi }, (_, i) => i + 1).map((c) => {
      const barra = h("span", { class: "livello-presa" }), testo = h("span", { class: "num" }, "");
      barre.set(c, [barra, testo]);
      return h("label", { class: "ingresso" }, h("input", { type: "checkbox", checked: scelti.has(c), disabled: Boolean(p), su: { change: (e) => { if (e.target.checked) scelti.add(c); else scelti.delete(c); ricorda("canali", [...scelti]); disegna(); } } }), h("span", { class: "chi" }, `Ingresso ${c}`), h("span", { class: "pista" }, barra), testo);
    }));
    const vuoto = !scelte().canali.length;
    svuota(comandi, registra ? pulsante("Ferma e salva", conCura(() => manda("ferma")), { tipo: "primo", icona: "ferma" })
      : pulsante("Registra", conCura(() => { picco.length = 0; return manda("registra", { ...scelte(), progetto_id: progetto, nome: nome.value, ...(resa ? { resa_id: resa, uscita } : {}) }); }), { tipo: "pericolo", disabled: vuoto || !progetto }),
    !registra && (p ? pulsante("Chiudi i livelli", conCura(() => manda("ferma"))) : pulsante("Prova i livelli", conCura(() => { picco.length = 0; return manda("prova", scelte()); }), { disabled: vuoto })),
    !p && pulsante("Aggiorna le schede", conCura(() => manda("aggiorna")), { tipo: "piatto" }), ora);
    svuota(corpo, h("section", { class: "sezione" }, h("header", null, h("h2", null, "Da dove a dove")), dove), h("section", { class: "sezione" }, h("header", null, h("h2", null, "Ingressi")), h("div", { class: "dentro" }, ingressi, comandi, nota, spazio, buchi)));
    muovi();
  }
  function quantoResta() {
    const p = s?.stato?.presa, dal = p?.registra ? p : { canali: scelte().canali, freq, secondi: 0 }, alMinuto = dal.canali.length * 3 * dal.freq * 60;
    if (!alMinuto) return svuota(spazio);
    // la registrazione nasce sul disco del ponte e poi si copia nello studio: se è lo stesso disco serve il doppio
    const fatti = dal.secondi / 60 * alMinuto, studio = (s.libero_studio ?? Infinity) - fatti, stesso = Math.abs((s.libero_studio ?? Infinity) + 512 * 2 ** 20 - (s.stato.libero ?? 0) - 200 * 2 ** 20) < 1e8;
    const posto = stesso ? studio / 2 : studio, disco = Math.min(s.stato.libero ?? Infinity, posto), tetto = TETTO - fatti, min = Math.max(0, Math.min(disco, tetto)) / alMinuto, poco = min < 30;
    spazio.classList.toggle("testo-attenzione", poco);
    spazio.textContent = posto <= 0 ? "Sul disco dello studio non c'è posto: la registrazione resterà sul computer."
      : tetto <= 0 ? "Oltre 4 GB: lo studio non prende questa registrazione, resterà sul computer."
      : `${p?.registra ? "Restano" : "Si può registrare per"} ${durata(min)}: ${disco < tetto ? "poi il disco è pieno" : "lo studio prende file fino a 4 GB"}.${poco ? ` ${disco < tetto ? "Libera spazio, oppure usa" : "Usa"} meno ingressi o una frequenza più bassa.` : ""}`;
  }
  function doveBuchi() {
    const u = s?.stato?.ultima, dove = u?.buchi ?? [];
    buchi.textContent = !u || s.stato.presa ? "" : [u.persi && `«${u.nome}» ha ${quante(u.persi, "buco", "buchi")}, a ${dove.slice(0, 8).map((x) => tempo(x, true)).join("; ")}${u.persi > 8 ? "; e altri" : ""}.`,
      u.buchi_mix && `Mentre registravi «${u.nome}» il mix in cuffia si è interrotto ${quante(u.buchi_mix, "volta", "volte")}.`].filter(Boolean).join(" ");
  }
  function muovi() {
    if (!s?.vivo || !scheda()) return;
    quantoResta(); doveBuchi();
    const p = s?.stato?.presa, i = s?.stato?.invio;
    if (p) p.canali.forEach((c, k) => {
      const v = p.livelli[k], b = barre.get(c); if (!b) return;
      picco[c] = Math.max(picco[c] ?? 0, v);
      b[0].style.setProperty("--p", limita(1 + 20 * Math.log10(Math.max(v, 1e-6)) / 60, 0, 1).toFixed(3));
      b[1].textContent = picco[c] >= 0.999 ? "Satura" : picco[c] > 1e-5 ? `${numero(20 * Math.log10(picco[c]))} dB` : "Silenzio"; b[1].classList.toggle("testo-errore", picco[c] >= 0.999);
    }); else for (const [b] of barre.values()) b.style.setProperty("--p", 0);
    ora.textContent = tempo(p?.registra ? p.secondi : 0, true); ora.classList.toggle("accesa", Boolean(p?.registra));
    nota.textContent = s?.in_attesa ? IN_CODA[s.in_attesa] : p?.persi ? `Buchi nel segnale: ${p.persi}. Chiudi gli altri programmi o abbassa la frequenza.`
      : p?.buchi_mix ? `Il mix in cuffia si è interrotto: ${quante(p.buchi_mix, "volta", "volte")}. La registrazione è intera.`
      : i && i.frazione < 1 ? `Salvo «${i.nome}» nel progetto, ${Math.round(i.frazione * 100)}%` : p?.registra ? `Registro ${quante(p.canali.length, "ingresso", "ingressi")} a ${kHz(p.freq)}, 24 bit${p.ritardo_ms ? `. Ritardo tolto: ${numero(p.ritardo_ms)} ms, dichiarato dal driver` : ""}` : "";
    const ferme = s?.stato?.ferme?.length ?? 0;
    if (ferme && !p && !(i && i.frazione < 1)) svuota(nota, `${quante(ferme, "registrazione è rimasta", "registrazioni sono rimaste")} sul computer. `, pulsante("Rimanda", conCura(() => manda("rimanda")), { tipo: "piatto" }));
  }
  async function giro() {
    clearTimeout(orologio);
    try {
      const n = await leggi("/ponte"); if (chiusa) return;
      s = n;
      const f = JSON.stringify([n.casa, n.vivo, n.stato?.schede, n.stato?.presa?.registra, Boolean(n.stato?.presa)]);
      if (f !== firma) { firma = f; disegna(); }
      if (n.stato?.errore && (n.stato.errore !== errore || n.stato.fatto !== fatto)) avvisa(n.stato.errore, { tipo: "errore" });       // lo stesso errore a un comando nuovo si ripete
      errore = n.stato?.errore ?? null; fatto = n.stato?.fatto ?? null;
      const i = n.stato?.invio?.frazione ?? 1; if (invio < 1 && i >= 1 && !errore) avvisa("Registrazione nel progetto", { tipo: "ok", azione: { testo: "Apri", fai: () => { location.hash = `#/progetto/${progetto}`; } } });
      invio = i; muovi();
    } catch (e) { if (!s) avvisaErrore(e); }
    clearTimeout(orologio); if (!chiusa) orologio = setTimeout(giro, s?.stato?.presa || s?.in_attesa ? 120 : 1000);
  }
  const pagina = h("div", { class: "pagina" }, h("div", { class: "capo" }, h("div", { class: "titoli" }, h("h1", null, "Registra"))), corpo);
  await mixPronti(); await giro();
  return { titolo: "Registra", el: pagina, chiudi() { chiusa = true; clearTimeout(orologio); if (s?.in_attesa === "prova" || (s?.stato?.presa && !s.stato.presa.registra)) crea("/ponte", { azione: "ferma" }).catch(() => {}); } };
}
