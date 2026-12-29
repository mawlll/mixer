// «A parole»: le frasi fanno quello che dicono, o niente. Senza browser: node --test tests/e2e/parole.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// i moduli del pannello non hanno package.json: si caricano come moduli da testo, con dom.js ridotto alle tre funzioni che servono
const dom = "export const limita=(v,a,b)=>Math.min(b,Math.max(a,v));export const numero=(v)=>String(Math.round(v*10)/10);export const valoreTesto=(v)=>`${v} Hz`;";
const url = (t) => `data:text/javascript,${encodeURIComponent(t)}`;
const { capisci, esegui } = await import(url(readFileSync(new URL("../../pannello/statici/js/parole.js", import.meta.url), "utf8").replace("./dom.js", url(dom))));

const CASI = {
  "voce più avanti": ["Voce", 1], "voce più indietro": ["Voce", -1], "meno voce": ["Voce", -1], "alza la voce": ["Voce", 1], "abbassa un po' la voce": ["Voce", -0.5],
  "voce più bassa": ["Voce", -1], "voce meno bassa": ["Voce", 1], "batteria più bassa": ["Batteria", -1], "cori più bassi": ["Cori", -1], "cori più alti": ["Cori", 1], "chitarre più basse": ["Chitarre", -1],
  "la voce è troppo alta": ["Voce", -1], "la voce è troppo bassa": ["Voce", 1], "batteria molto più forte": ["Batteria", 2], "voce più forte della batteria": ["Voce", 1],
  "più basso": ["Basso", 1], "alza il basso": ["Basso", 1], "abbassa il basso": ["Basso", -1], "basso più forte": ["Basso", 1], "basso più basso": ["Basso", -1], "pianoforte più forte": ["Tastiere", 1],
  "meno bassi": ["Bassi", -1], "più bassi": ["Bassi", 1], "troppi bassi": ["Bassi", -1], "piu bassi": ["Bassi", 1], "voce con meno bassi": ["Bassi, voce", -1], "meno bassi sulla voce": ["Bassi, voce", -1],
  "più caldo": ["Calore", 1], "più freddo": ["Calore", -1], "voce più calda": ["Calore, voce", 1], "chitarra meno calda": ["Calore, chitarre", -1],
  "più aria": ["Aria", 1], "più scuro": ["Aria", -1], "meno scuro": ["Aria", 1], "più alti": ["Aria", 1], "più morbido": ["Asprezza", -1], "voce meno aspra": ["Asprezza, voce", -1],
  "più spazio": ["Spazio", 1], "più asciutto": ["Spazio", -1], "batteria più asciutta": ["Spazio, batteria", -1], "più riverbero sulla voce": ["Spazio, voce", 1], "togli il riverbero dalla voce": ["Spazio, voce", -1], "troppo poco riverbero": ["Spazio", 1],
  "più compatto": ["Compattezza", 1], "più aperto": ["Compattezza", -1], "più largo": ["Larghezza", 1], "più stretto": ["Larghezza", -1], "più grinta": ["Grinta", 1],
  "voce più cattiva": null, "voce e batteria più forti": null, "più caldo e meno bassi": null, "non alzare la voce": null, "voce": null, "ciao": null, "": null, "più bassi ma meno voce": null,
};
test("ogni frase dice comando e verso giusti", () => {
  const sbagli = Object.entries(CASI).map(([f, atteso]) => { const r = capisci(f); return [f, r && [r.comando.nome, r.d], atteso]; }).filter(([, a, b]) => JSON.stringify(a) !== JSON.stringify(b));
  assert.deepEqual(sbagli, []);
});
test("una qualità detta di una parte tocca solo quella parte", () => {
  const traccia = () => ({ mute: false, gain_db: 0, eq: [], mandate: { riverbero_db: -20 } }), r = { tracce: { 1: traccia(), 2: traccia() }, master: { eq: [] }, riverbero: { attivo: true } };
  const stato = { insieme(_, f) { f((via, v) => { const k = via.at(-1); via.slice(0, -1).reduce((o, x) => o[x], r)[k] = v; }, (via) => via.reduce((o, x) => o[x], r)); } };
  const tracce = [{ id: 1, nome: "V", ruolo: "voce" }, { id: 2, nome: "B", ruolo: "batteria" }], fai = (f) => { const c = capisci(f); return esegui(c.comando, c.d, stato, tracce); };
  fai("voce più calda");
  assert.equal(r.tracce[1].eq.length, 2); assert.equal(r.tracce[1].gain_db, 0); assert.equal(r.tracce[2].eq.length, 0); assert.equal(r.master.eq.length, 0);
  fai("togli il riverbero dalla voce");
  assert.equal(r.tracce[1].mandate.riverbero_db, -22); assert.equal(r.tracce[2].mandate.riverbero_db, -20); assert.equal(r.tracce[1].gain_db, 0);
  assert.throws(() => fai("più riverbero sulle chitarre"), /Non c'è una traccia/);
});
