// Attrezzi comuni alle prove col browser. Playwright non è del progetto: si usa quello che c'è già.
//   PLAYWRIGHT=<cartella del pacchetto playwright o playwright-core>   STUDIO=http://127.0.0.1:28485
import { pathToFileURL } from "node:url";
import { mkdirSync } from "node:fs";
import path from "node:path";

export const STUDIO = process.env.STUDIO ?? "http://127.0.0.1:28485";
export const FOTO = process.env.FOTO ?? path.join(process.env.TEMP ?? "/tmp", "mixaggio_e2e");
mkdirSync(FOTO, { recursive: true });

export async function browser() {
  const { default: pw, chromium } = await import(process.env.PLAYWRIGHT ? pathToFileURL(path.join(process.env.PLAYWRIGHT, "index.js")).href : "playwright");
  return (chromium ?? pw.chromium).launch({ args: ["--autoplay-policy=no-user-gesture-required"] });
}
/** Pagina nuova che raccoglie ogni errore: console, eccezioni, violazioni della CSP, risposte 4xx/5xx non attese. */
export async function pagina(b, opzioni = {}) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 }, locale: "it-IT", ...opzioni }), p = await c.newPage();
  p.errori = [];
  p.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") p.errori.push(`console: ${m.text()}`); });
  p.on("pageerror", (e) => p.errori.push(`eccezione: ${e.message}`));
  p.on("response", (r) => { if (r.status() >= 400) p.errori.push(`${r.status()} ${r.url()}`); });
  p.vai = async (via) => { await p.goto(`${STUDIO}/#/${via}`); await p.waitForSelector("main > *:not(.vuoto)"); };
  p.foto = (nome, altro) => p.screenshot({ path: path.join(FOTO, `${nome}.png`), ...altro });
  return p;
}
export async function api(via, metodo = "GET", corpo) {
  const r = await fetch(`${STUDIO}/api${via}`, { method: metodo, headers: corpo ? { "Content-Type": "application/json" } : {}, body: corpo && JSON.stringify(corpo) });
  const d = await r.json();
  if (!r.ok) throw new Error(`${metodo} ${via}: ${r.status} ${d.errore}`);
  return d;
}
export async function finche(f, ms = 15000, che = "condizione") {
  for (const fine = Date.now() + ms; Date.now() < fine;) { const v = await f(); if (v) return v; await new Promise((x) => setTimeout(x, 60)); }
  throw new Error(`Tempo scaduto: ${che}`);
}
export const lavoriFiniti = () => finche(async () => (await api("/lavori?aperti=1")).length === 0, 30000, "lavori ancora aperti");
