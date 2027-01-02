// Anteprima dal vivo: il mix del Banco suonato da Web Audio su un tratto in ciclo, con le formule del motore.
// Riceve la foto nuova e quella vecchia dei parametri e tocca solo i canali cambiati (confronto fra riferimenti).
// In fondo c'è lo stesso finale della resa (volume e limiter). Differenze dichiarate: il volume finale si stima sul tratto
// che suona, finché non c'è una resa di questa versione; «abbina» usa la curva dell'ultima resa.
import { byte } from "../api.js";
import { NODO, Q_FILTRO } from "./filtri.js";
import { automazioneDb, guadagno, impulsoRiverbero } from "./dinamica.js";
import { LAT_LIMITER, LAT_SAT } from "./finale.js";
import { curvaAbbina, VolumeFinale } from "./volume.js";
import { GIUNTA_S, cuci, stacca } from "./confronto.js";

export const FS = 48000;
export const BUS = ["voci", "batteria", "strumenti"];
const LISCIO = 0.008;                 // s: costante con cui i guadagni inseguono i comandi
const FREQ_CURVA = 8000;              // Hz: la curva di automazione è un segnale lento, basta e avanza
const PRESE = 3;                      // scaricamenti insieme
const MASSIMO = 120;                  // s: come ANTEPRIMA_MAX_S in comune/schema.py, oltre il server rifiuta

function verso(param, v, t, subito) {
  if (subito) { param.cancelScheduledValues(0); param.value = v; param.setValueAtTime(v, t); }
  else { param.cancelScheduledValues(t); param.setTargetAtTime(v, t, LISCIO); }
}

const media = (v) => v.reduce((a, x) => a + x, 0) / v.length, inLufs = (m) => (m > 1e-9 ? -0.691 + 10 * Math.log10(m) : null);
/** La saturazione sovracampionata esce 40 campioni dopo: chi non satura aspetta, o microfoni vicini farebbero pettine. */
const inPari = (ctx) => new DelayNode(ctx, { maxDelayTime: 0.01, delayTime: LAT_SAT / FS });
const mobili = (eq) => { const b = eq.filter((x) => x.attivo && x.din_db && x.tipo !== "notch"); return b.length ? b : null; };

// spento = livello zero: un effetto tolto dal processore lascerebbe passare la mandata così com'è
const ecoDi = (p, acceso) => ({ ...p, attivo: true, livello_db: acceso ? p.livello_db : -60 });

/** Catena di un canale: ingresso → … → uscita. I nodi nascono quando servono; se cambia chi è acceso si ricollega. */
class Catena {
  effetti = new Map(); eq = []; filtri = { hpf: [], lpf: [] }; riduzioni = {}; #firma = null; #attesa = 0;
  constructor(a, tipo) {
    this.a = a; this.tipo = tipo;     // "traccia" | "bus" | "master"
    this.ingresso = a.ctx.createGain(); this.uscita = a.ctx.createGain(); this.spia = a.ctx.createGain();
    this.ingresso.connect(this.spia); this.spia.connect(this.uscita);
  }
  #effetto(nome, blocchi, parametri) {
    let n = this.effetti.get(nome);
    if (!n) {
      n = new AudioWorkletNode(this.a.ctx, "mixaggio-effetti", { numberOfInputs: 2, processorOptions: { blocchi, parametri } });
      n.port.onmessage = (e) => { for (const [k, v] of Object.entries(e.data)) this.riduzioni[k] = { ...v, quando: performance.now() }; };
      this.effetti.set(nome, n);
    } else n.port.postMessage(parametri);
    return n;
  }
  /** Collega (o stacca) la traccia che comanda il compressore al secondo ingresso. */
  #comando(p) {
    const din = this.effetti.get("din"), da = din && p.compressore.attivo && p.compressore.comando_id ? this.a.chiave(p.compressore.comando_id, this.tipo) : null;
    if (da === this.capo) return;
    if (this.capo && din) try { this.capo.disconnect(din, 0, 1); } catch { /* già staccata */ }
    da?.connect(din, 0, 1);
    this.capo = da;
  }
  #campo(p) {
    if (this.tipo === "bus" || (this.tipo === "traccia" && this.mono)) return null;
    return p.larghezza !== 1 || (p.mono_sotto_hz ?? 0) > 0 ? { campo: { larghezza: p.larghezza, mono_sotto_hz: p.mono_sotto_hz ?? 0 } } : null;
  }
  applica(p, subito = false) {
    const t = this.a.ctx.currentTime, fila = [];
    const campo = this.#campo(p), nodoCampo = campo && (() => this.#effetto("campo", ["campo"], campo));
    if (this.tipo === "traccia" && nodoCampo) fila.push(["campo", nodoCampo]);
    for (const k of ["hpf", "lpf"]) if (p[k]?.attivo) {
      const passaggi = Q_FILTRO[p[k].pendenza];
      passaggi.forEach((q, i) => {
        const f = (this.filtri[k][i] ??= new BiquadFilterNode(this.a.ctx, { type: NODO[k === "hpf" ? "passa_alto" : "passa_basso"], frequency: p[k].freq }));
        f.Q.value = 20 * Math.log10(q);
        if (f.frequency.value !== p[k].freq) verso(f.frequency, p[k].freq, t, subito);
        fila.push([`${k}${i}/${passaggi.length}`, () => f]);
      });
    }
    if (p.gate?.attivo) fila.push(["gate", () => this.#effetto("gate", ["gate"], { gate: p.gate })]);
    p.eq.forEach((b, i) => {
      if (!b.attivo) return;
      let f = this.eq[i];
      if (!f || f.type !== NODO[b.tipo]) f = this.eq[i] = new BiquadFilterNode(this.a.ctx, { type: NODO[b.tipo], frequency: b.freq, gain: b.gain_db, Q: b.q });
      else { verso(f.frequency, b.freq, t, subito); verso(f.gain, b.gain_db, t, subito); verso(f.Q, b.q, t, subito); }
      f._n ??= Catena.conta++;
      fila.push([`eq${f._n}`, () => f]);
    });
    fila.push(["spia", () => this.spia]);
    const eqdin = mobili(p.eq), din = { eqdin, compressore: p.compressore, deesser: p.deesser ?? null, saturazione: p.saturazione };
    if (eqdin || p.compressore.attivo || p.deesser?.attivo || p.saturazione.attivo) fila.push(["din", () => this.#effetto("din", ["eqdin", "compressore", "deesser", "saturazione"], din)]);
    if (this.tipo !== "master" && !p.saturazione.attivo) fila.push(["pari", () => (this.pari ??= inPari(this.a.ctx))]);
    if (this.tipo === "master" && nodoCampo) fila.push(["campo", nodoCampo]);

    const nodi = fila.map(([, f]) => f()), firma = fila.map(([k]) => k).join(" ");
    this.#comando(p);
    if (firma === this.#firma) return;
    const primo = this.#firma === null;
    this.#firma = firma;
    clearTimeout(this.#attesa);
    const collega = () => {
      this.ingresso.disconnect(); this.spia.disconnect(); this.pari?.disconnect();
      for (const f of [...this.filtri.hpf, ...this.filtri.lpf, ...this.eq, ...this.effetti.values()]) f?.disconnect();
      [this.ingresso, ...nodi, this.uscita].reduce((x, y) => { x.connect(y); return y; });
      // un processore appena spento non deve ricordare il suono di prima
      if (!firma.includes("gate")) this.#spegni("gate");
      if (!firma.includes("din")) this.#spegni("din");
      this.a.agganciaSpettro();
      this.uscita.gain.setTargetAtTime(1, this.a.ctx.currentTime, 0.004);
    };
    if (primo || subito || !this.a.suona) collega();
    else { verso(this.uscita.gain, 0, t, false); this.#attesa = setTimeout(collega, 30); }      // giunta senza schiocco
  }
  #spegni(nome) { const n = this.effetti.get(nome); if (n) { if (nome === "din" && this.capo) { try { this.capo.disconnect(n, 0, 1); } catch { /* già staccata */ } this.capo = null; } n.port.postMessage({ fine: 1 }); n.port.close(); this.effetti.delete(nome); } }
  butta() { clearTimeout(this.#attesa); for (const k of [...this.effetti.keys()]) this.#spegni(k); for (const n of [this.ingresso, this.spia, this.uscita, this.pari]) n?.disconnect(); }
  static conta = 0;
}

export class Anteprima extends EventTarget {
  suona = false; tracce = new Map(); buffer = new Map(); da = 0; a = 0; caricate = 0; daCaricare = 0; livelli = null; breve = []; blocchi = []; scelto = null; vuole = false; mono = false; attenuato = false; finale = true; limiter = null; volumeFinale = new VolumeFinale();
  #t0 = 0; #scarto = 0; #taglia = null; #moduli = null; #riv = null; #sospendi = 0; #giro = 0; #pezzi = 0;

  get durata() { return this.a - this.da; }
  get carica() { return this.caricate < this.daCaricare; }

  /** Il contesto audio nasce al primo gesto dell'utente (regola dei browser). */
  async #accendi() {
    if (!this.ctx) {
      this.ctx = new AudioContext({ sampleRate: FS, latencyHint: "interactive" });
      this.#moduli = this.ctx.audioWorklet.addModule(new URL("./worklet.js", import.meta.url));
      this.#moduli.catch(() => { this.ctx.close(); this.ctx = null; });
    }
    await this.#moduli;
  }

  /** elenco = tracce del brano (nell'ordine del banco). Rifà il banco audio se le tracce sono cambiate. */
  prepara(elenco, parametri, da, a) {
    this.elenco = elenco; this.p = parametri;
    if (this.ctx && this.tracce.size) { const stava = this.suona || this.vuole; this.ferma(true); this.#smonta(); if (stava) queueMicrotask(() => this.avvia().catch(() => {})); }
    this.tratto(da, a);
  }
  tratto(da, a) {
    if (da === this.da && a === this.a) return;
    this.da = da; this.a = a;
    this.#taglia?.abort(); this.buffer.clear(); this.caricate = this.daCaricare = 0;
    const stava = this.suona || this.vuole;
    this.ferma(true);
    this.#scarto = 0;
    if (stava) this.avvia().catch((e) => this.#di("errore", e)); else this.#di("stato");
  }

  // ---------------------------------------------------------------- costruzione
  #monta() {
    const c = this.ctx, p = this.p, guad = (v = 1) => new GainNode(c, { gain: v });
    this.ascolto = guad(this.#forza());
    // solo per chi ascolta: la somma in mono sta dopo i misuratori e non tocca il mix
    this.somma1 = new GainNode(c, { gain: 1, channelCount: this.mono ? 1 : 2, channelCountMode: "explicit" });
    this.fine = guad(0);
    this.master = new Catena(this, "master");
    this.somma = new GainNode(c, { gain: 1, channelCount: 2, channelCountMode: "explicit" });
    this.somma.connect(this.master.ingresso);
    // tracce dirette, riverbero ed eco non passano da un gruppo: aspettano come i gruppi
    this.diretto = new GainNode(c, { gain: 1, channelCount: 2, channelCountMode: "explicit" });
    this.pariDiretto = inPari(c); this.diretto.connect(this.pariDiretto).connect(this.somma);
    this.abbina = new ConvolverNode(c, { disableNormalization: true });
    this.sfuma = guad(1); this.sfuma.channelCount = 2; this.sfuma.channelCountMode = "explicit";
    this.chiusura = new AudioWorkletNode(c, "mixaggio-finale", { outputChannelCount: [2], channelCount: 2, channelCountMode: "explicit", processorOptions: { parametri: this.#finale() } });
    this.chiusura.port.onmessage = (e) => this.#racconta(e.data);
    this.sfuma.connect(this.chiusura);
    this.chiusura.connect(this.fine).connect(this.somma1).connect(this.ascolto).connect(c.destination);
    this.misura = new AudioWorkletNode(c, "mixaggio-misura", { numberOfInputs: this.elenco.length + BUS.length + 1 });
    this.misura.connect(guad(0)).connect(c.destination);      // collegata, muta: altrimenti il browser non la fa girare
    this.misura.port.onmessage = (e) => {
      this.livelli = e.data; this.breve.push(e.data.at(-1));
      if (this.breve.length > 94) this.breve.shift();         // 94 pezzi da 32 ms = 3 s
      if (++this.#pezzi % 3 === 0 && this.breve.length >= 12 && this.blocchi.length < 40000) this.blocchi.push(media(this.breve.slice(-12)));   // blocchi da 384 ms, uno ogni 96
      this.#di("livelli");
    };
    this.spettro = new AnalyserNode(c, { fftSize: 8192, smoothingTimeConstant: 0.8, minDecibels: -100, maxDecibels: 0 });
    this.bus = {};
    BUS.forEach((b, i) => {
      const catena = new Catena(this, "bus"), somma = new GainNode(c, { channelCount: 2, channelCountMode: "explicit" }), g = guad();
      somma.connect(catena.ingresso); catena.uscita.connect(g).connect(this.somma);
      g.connect(this.misura, 0, this.elenco.length + i);
      this.bus[b] = { somma, catena, g };
    });
    this.chiusura.connect(this.misura, 0, this.elenco.length + BUS.length);
    this.master.applica(p.master, true);
    this.#imita();

    this.riv = { somma: new GainNode(c, { channelCount: 2, channelCountMode: "explicit" }), conv: new ConvolverNode(c, { disableNormalization: true }), g: guad(0) };
    this.riv.conv.connect(this.riv.g).connect(this.diretto);
    this.eco = { somma: new GainNode(c, { channelCount: 2, channelCountMode: "explicit" }),
      nodo: new AudioWorkletNode(c, "mixaggio-effetti", { outputChannelCount: [2], channelCount: 2, channelCountMode: "explicit", processorOptions: { blocchi: ["eco"], parametri: { eco: ecoDi(p.eco, false) } } }) };
    this.eco.somma.connect(this.eco.nodo);
    this.eco.nodo.connect(this.diretto);

    this.elenco.forEach((t, i) => {
      const catena = new Catena(this, "traccia"), fader = guad(0), curva = guad(1), porta = guad(0), pan = new StereoPannerNode(c), r = guad(0), e = guad(0);
      catena.mono = t.canali === 1;
      catena.uscita.connect(fader).connect(curva).connect(porta).connect(pan);
      pan.connect(r).connect(this.riv.somma); pan.connect(e).connect(this.eco.somma);
      pan.connect(this.misura, 0, i);
      this.tracce.set(t.id, { id: t.id, nuda: guad(1), catena, fader, curva, porta, pan, r, e, bus: null, sorgente: null, lenta: null });
    });
    for (const t of this.tracce.values()) this.#applicaTraccia(t, p.tracce[t.id], null, true);
    for (const b of BUS) this.#applicaBus(b, p.bus[b], true);           // dopo le tracce: una può comandarne il compressore
    this.#porte(true);
    this.#riverbero(true); this.#mandate();
  }
  #smonta() {
    for (const t of this.tracce.values()) { t.catena.butta(); t.pan.disconnect(); t.nuda.disconnect(); t.nudaPari?.disconnect(); }
    for (const b of Object.values(this.bus)) { b.catena.butta(); b.g.disconnect(); b.somma.disconnect(); }
    this.master.butta(); this.somma.disconnect(); this.riv.conv.disconnect(); this.riv.somma.disconnect();
    this.eco.nodo.port.postMessage({ fine: 1 }); this.eco.nodo.disconnect(); this.eco.somma.disconnect();
    this.chiusura.port.postMessage({ fine: 1 }); this.chiusura.disconnect(); this.diretto.disconnect(); this.pariDiretto.disconnect(); this.abbina.disconnect(); this.sfuma.disconnect(); this.lentaSfuma = null; this.agganciata = false;
    this.misura.port.postMessage(0); this.misura.disconnect(); this.ascolto.disconnect();
    this.tracce.clear(); this.livelli = null; this.breve = [];
    clearTimeout(this.#riv); this.impulso = null;
  }

  // ---------------------------------------------------------------- il finale: abbina, dissolvenze, volume, limiter
  /** Segnale grezzo di una traccia (prima di tutto, muto compreso) per chi si fa comandare. Un gruppo lo sente in pari col suo ingresso. */
  chiave(id, tipo) {
    const t = this.tracce.get(id);
    if (!t || tipo !== "bus") return t?.nuda ?? null;
    if (!t.nudaPari) { t.nudaPari = inPari(this.ctx); t.nuda.connect(t.nudaPari); }
    return t.nudaPari;
  }
  #finale() {
    const { limiter: l } = this.p.master;
    return { guadagno_db: this.finale ? this.volumeFinale.db : 0, attivo: this.finale && l.attivo, tetto_db: l.tetto_db, rilascio_ms: l.rilascio_ms, bande: l.bande ?? 1 };
  }
  #racconta(r) {
    if (!this.suona) return;
    this.limiter = { ...r, quando: performance.now() };
    if (this.finale && this.volumeFinale.senti(r, this.p.master.lufs)) this.chiusura.port.postMessage(this.#finale());
  }
  /** Ascolto come il file finito (volume e limiter) o il mix nudo, com'è prima. */
  comeIlFile(si) { this.finale = si; this.blocchi = []; this.breve = []; if (this.chiusura) this.chiusura.port.postMessage(this.#finale()); }
  /** Quello che dice l'ultima resa di questa versione: {guadagno_db (solo se i parametri sono ancora quelli), abbina}. */
  resaNota(r) {
    this.volumeFinale.noto = r?.guadagno_db ?? null;
    if (this.curva !== r?.abbina) { this.curva = r?.abbina ?? null; if (this.master) this.#imita(); }
  }
  #imita() {
    const p = this.p.master.abbina, chiave = p.attivo && this.curva ? `${p.intensita}` : "";
    if (chiave !== this.imitata || this.curva !== this.curvaUsata || !this.agganciata) {
      this.imitata = chiave; this.curvaUsata = this.curva; this.agganciata = true;
      if (chiave) { const h = curvaAbbina(this.curva, p.intensita), b = this.ctx.createBuffer(1, h.length, FS); b.copyToChannel(h, 0); this.abbina.buffer = b; }
      this.master.uscita.disconnect(); this.abbina.disconnect();
      if (chiave) this.master.uscita.connect(this.abbina).connect(this.sfuma); else this.master.uscita.connect(this.sfuma);
    }
  }
  /** Dissolvenze: contano solo se il tratto tocca l'inizio o la fine del brano. */
  #dissolvi(quando) {
    const d = this.p.master.dissolvenza ?? { inizio_s: 0, fine_s: 0 }, D = Math.max(...this.elenco.map((t) => t.durata_s ?? 0)), k = this.sfuma.gain;
    this.lentaSfuma?.stop(quando); this.lentaSfuma = null;
    k.cancelScheduledValues(0);
    if (!(d.inizio_s > this.da || (d.fine_s && this.a > D - d.fine_s))) { k.setValueAtTime(1, quando); return; }
    const pezzo = (u) => (u >= 1 ? 1 : u <= 0 ? 0 : Math.sin(Math.PI / 2 * u) ** 2);
    this.lentaSfuma = this.#lenta(k, quando, (t) => (d.inizio_s ? pezzo(t / d.inizio_s) : 1) * (d.fine_s ? pezzo((D - t) / d.fine_s) : 1));
  }

  // ---------------------------------------------------------------- parametri
  applica(nuova, vecchia) {
    this.p = nuova;
    if (!this.tracce.size) return;
    let porte = false;
    for (const t of this.tracce.values()) {
      const n = nuova.tracce[t.id], v = vecchia.tracce[t.id];
      if (!n || n === v) continue;
      this.#applicaTraccia(t, n, v);
      porte ||= !v || n.mute !== v.mute || n.solo !== v.solo || n.bus !== v.bus || n.compressore !== v.compressore;
    }
    for (const b of BUS) if (nuova.bus[b] !== vecchia.bus[b]) { this.#applicaBus(b, nuova.bus[b]); porte = true; }
    if (nuova.master !== vecchia.master) {
      this.master.applica(nuova.master); this.#imita(); this.chiusura.port.postMessage(this.#finale());
      if (this.suona && nuova.master.dissolvenza !== vecchia.master.dissolvenza) this.#dissolvi(this.ctx.currentTime + 0.02);
    }
    if (nuova.riverbero !== vecchia.riverbero) this.#riverbero();
    if (porte) this.#porte();
    if (porte || nuova.tracce !== vecchia.tracce || nuova.riverbero !== vecchia.riverbero || nuova.eco !== vecchia.eco) this.#mandate();
  }
  #applicaBus(b, p, subito = false) {
    this.bus[b].catena.applica(p, subito);
    verso(this.bus[b].g.gain, guadagno(p.gain_db), this.ctx.currentTime, subito);
  }
  #applicaTraccia(t, p, v, subito = false) {
    const ora = this.ctx.currentTime;
    if (p.inverti_fase !== v?.inverti_fase) verso(t.catena.ingresso.gain, p.inverti_fase ? -1 : 1, ora, subito);
    t.catena.applica(p, subito);
    if (p.gain_db !== v?.gain_db) verso(t.fader.gain, guadagno(p.gain_db), ora, subito);
    if (p.pan !== v?.pan) verso(t.pan.pan, p.pan, ora, subito);
    if (p.mandate !== v?.mandate) { verso(t.r.gain, guadagno(p.mandate.riverbero_db), ora, subito); verso(t.e.gain, guadagno(p.mandate.eco_db), ora, subito); }
    if (p.bus !== t.bus) {
      const dove = (b) => (b === "master" ? this.diretto : this.bus[b].somma);
      if (t.bus) t.pan.disconnect(dove(t.bus));
      t.pan.connect(dove(p.bus));
      t.bus = p.bus;
    }
    if (v && this.suona) {
      if (p.ritardo_ms !== v.ritardo_ms) this.#parti(t, ora + 0.02);
      else if (p.automazione !== v.automazione) this.#curva(t, ora + 0.02);
    }
  }
  /** Muto e solo: chi si sente. Le tracce mute non si scaricano finché non servono. */
  udibile(id) {
    const p = this.p.tracce[id], g = this.p.bus[p?.bus];
    return !!p && !p.mute && !g?.mute && (p.solo || !!g?.solo || ![...Object.values(this.p.tracce), ...Object.values(this.p.bus)].some((x) => x.solo));
  }
  /** Serve il suo audio: si sente, o comanda il compressore di qualcuno. */
  #serve(id) {
    return this.udibile(id) || [...Object.entries(this.p.tracce).filter(([k]) => this.udibile(k)).map(([, t]) => t), ...Object.values(this.p.bus)].some((x) => x.compressore.attivo && x.compressore.comando_id === id);
  }
  #porte(subito = false) {
    for (const t of this.tracce.values()) verso(t.porta.gain, this.udibile(t.id) ? 1 : 0, this.ctx.currentTime, subito);
    if (this.suona && !subito) this.#prendi().catch((e) => this.#di("errore", e));
  }
  #mandate() {
    const p = this.p, serve = (k) => Object.entries(p.tracce).some(([id, t]) => t.mandate[k] > -60 && this.udibile(id));
    const r = p.riverbero.attivo && p.riverbero.livello_db > -60 && serve("riverbero_db"), e = p.eco.attivo && p.eco.livello_db > -60 && serve("eco_db");
    // la convoluzione costa: gira solo se qualcuno ci manda qualcosa
    if (r !== !!this.riv.dentro) { this.riv.dentro = r; if (r) this.riv.somma.connect(this.riv.conv); else this.riv.somma.disconnect(); }
    verso(this.riv.g.gain, r ? guadagno(p.riverbero.livello_db) : 0, this.ctx.currentTime, false);
    if (p.eco !== this.eco.p || e !== this.eco.dentro) { this.eco.p = p.eco; this.eco.dentro = e; this.eco.nodo.port.postMessage({ eco: ecoDi(p.eco, e) }); }
  }
  #riverbero(subito = false) {
    const { livello_db, attivo, ...forma } = this.p.riverbero, chiave = JSON.stringify(forma);
    if (chiave === this.impulso) return;
    this.impulso = chiave;
    clearTimeout(this.#riv);
    const fai = () => {
      const h = impulsoRiverbero(this.p.riverbero), b = this.ctx.createBuffer(2, h[0].length, FS);
      h.forEach((x, c) => b.copyToChannel(x, c));
      this.riv.conv.buffer = b;
    };
    if (subito) fai(); else this.#riv = setTimeout(fai, 160);      // mentre si gira la manopola non si ricalcola a ogni scatto
  }

  // ---------------------------------------------------------------- audio
  async #prendi() {
    if (!this.#taglia || this.#taglia.signal.aborted) this.#taglia = new AbortController();
    const segnale = this.#taglia.signal, { da, a } = this, prima = da >= GIUNTA_S && a - da + GIUNTA_S <= MASSIMO;
    const mancano = this.elenco.filter((t) => this.#serve(t.id) && !this.buffer.has(t.id));
    if (!mancano.length) return;
    this.daCaricare += mancano.length;
    for (const t of mancano) this.buffer.set(t.id, null);           // prenotata: chi arriva dopo non la richiede
    this.#di("stato");
    const uno = async () => {
      for (let t; (t = mancano.shift());) {
        try {
          const b = await this.ctx.decodeAudioData(await byte(`/tracce/${t.id}/audio?da=${prima ? da - GIUNTA_S : da}&a=${a}`, { segnale }));
          if (segnale.aborted) return;
          const { buffer, testa } = prima ? stacca(this.ctx, b) : { buffer: b };
          cuci(buffer, testa);
          this.buffer.set(t.id, buffer);
          this.caricate++;
          const viva = this.tracce.get(t.id);
          if (this.suona && viva) this.#parti(viva, this.ctx.currentTime + 0.02);
        } catch (e) {
          if (segnale.aborted) return;
          for (const x of [t, ...mancano.splice(0)]) { this.buffer.delete(x.id); this.daCaricare--; }       // anche le prenotate mai chieste, o resterebbero mute
          throw e;
        } finally { if (!segnale.aborted) this.#di("stato"); }
      }
    };
    await Promise.all(Array.from({ length: Math.min(PRESE, mancano.length) }, uno));
  }

  /** Lunghezza vera del ciclo: quella dei campioni arrivati, non quella chiesta. */
  #ciclo() { for (const b of this.buffer.values()) if (b) return b.duration; return this.durata; }
  #parti(t, quando) {
    const b = this.buffer.get(t.id), p = this.p.tracce[t.id];
    if (!b || !p) return;
    this.#stacca(t, quando);
    const ciclo = this.#ciclo(), g = new GainNode(this.ctx, { gain: 0 }), s = new AudioBufferSourceNode(this.ctx, { buffer: b, loop: true });
    // il ritardo sposta il punto di lettura: preciso al campione, senza latenza anche per gli anticipi
    const punto = (((quando - this.#t0) - Math.round(p.ritardo_ms * 48) / FS) % ciclo + ciclo) % ciclo;
    s.connect(g).connect(t.catena.ingresso); g.connect(t.nuda);
    g.gain.setValueAtTime(0, quando); g.gain.linearRampToValueAtTime(1, quando + 0.005);
    s.start(quando, punto);
    t.sorgente = { s, g };
    this.#curva(t, quando);
  }
  #curva(t, quando) {
    t.lenta?.stop(quando); t.lenta = null;
    const punti = this.p.tracce[t.id].automazione, k = t.curva.gain;
    k.cancelScheduledValues(0);
    if (!punti.length) { k.setValueAtTime(1, quando); return; }
    t.lenta = this.#lenta(k, quando, (x) => guadagno(automazioneDb(punti, x)));
  }
  /** Un guadagno che cambia piano lungo il tratto in ciclo: `f(secondi nel brano)`. Il guadagno è 0 più il segnale della curva. */
  #lenta(k, quando, f) {
    const ciclo = this.#ciclo(), n = Math.max(2, Math.round(ciclo * FREQ_CURVA)), b = this.ctx.createBuffer(1, n, FREQ_CURVA), v = b.getChannelData(0);
    for (let i = 0; i < n; i++) v[i] = f(this.da + i / FREQ_CURVA);
    k.setValueAtTime(0, quando);
    const s = new AudioBufferSourceNode(this.ctx, { buffer: b, loop: true });
    s.connect(k);
    s.start(quando, (quando - this.#t0) % ciclo);
    return s;
  }
  #stacca(t, quando) {
    if (t.sorgente) { const { s, g } = t.sorgente; g.gain.cancelScheduledValues(quando); g.gain.setTargetAtTime(0, quando, 0.003); s.stop(quando + 0.03); t.sorgente = null; }
    t.lenta?.stop(quando + 0.03); t.lenta = null;
  }

  async avvia() {
    if (this.suona) return;
    const giro = ++this.#giro;
    clearTimeout(this.#sospendi);
    this.vuole = true; this.#di("stato");
    try {
      await this.#accendi();
      await this.ctx.resume();
      if (!this.tracce.size) this.#monta();
      await this.#prendi();
    } catch (e) { if (giro === this.#giro) { this.vuole = false; this.#di("stato"); } throw e; }
    if (giro !== this.#giro || !this.vuole) return;
    this.suona = true; this.vuole = false;
    const via = this.ctx.currentTime + 0.06;
    this.#t0 = via - this.#scarto;
    this.breve = []; this.blocchi = [];
    for (const t of this.tracce.values()) this.#parti(t, via);
    this.volumeFinale.riparti(); this.#dissolvi(via);
    this.fine.gain.cancelScheduledValues(0); this.fine.gain.setTargetAtTime(1, this.ctx.currentTime, 0.004);
    this.#di("stato");
    this.#prendi().catch((e) => this.#di("errore", e));             // accese mentre si caricavano le altre
  }
  ferma(inizio = false) {
    this.#giro++; this.vuole = false;
    if (this.suona) {
      this.#scarto = this.posizione() - this.da;
      this.suona = false;
      const ora = this.ctx.currentTime;
      for (const t of this.tracce.values()) this.#stacca(t, ora);
      this.fine.gain.cancelScheduledValues(0); this.fine.gain.setTargetAtTime(0, ora, 0.01);
      this.livelli = null; this.breve = []; this.limiter = null;
      this.lentaSfuma?.stop(ora + 0.1); this.lentaSfuma = null;
      this.#sospendi = setTimeout(() => { if (!this.suona) this.ctx?.suspend(); }, 1500);
    }
    if (inizio) this.#scarto = 0;
    this.#di("stato"); this.#di("livelli");
  }
  vai(t) {
    if (t < this.da || t >= this.a) return;
    this.#scarto = t - this.da;
    if (this.suona) { const via = this.ctx.currentTime + 0.03; this.#t0 = via - this.#scarto; for (const x of this.tracce.values()) this.#parti(x, via); this.#dissolvi(via); }
    this.#di("stato");
  }
  /** Secondi nel brano di quello che si sente adesso. */
  posizione() {
    if (!this.suona) return this.da + this.#scarto;
    const ciclo = this.#ciclo(), t = this.ctx.currentTime - (this.ctx.outputLatency || 0) - (LAT_LIMITER + 2 * LAT_SAT) / FS - this.#t0;
    return this.da + ((t % ciclo) + ciclo) % ciclo;
  }
  #forza() { return (this.volume ?? 1) * (this.attenuato ? 0.1 : 1); }
  #volume() { if (this.ascolto && this.ctx) verso(this.ascolto.gain, this.#forza(), this.ctx.currentTime, false); }
  volumeAscolto(v) { this.volume = v; this.#volume(); }
  /** Abbassa l'ascolto di 20 dB senza perdere il volume scelto. */
  attenua(si) { this.attenuato = si; this.#volume(); }
  /** Ascolto in mono: metà della somma di sinistra e destra, su tutti e due i lati. Il cambio passa per un attimo di silenzio, o si sente uno schiocco. */
  inMono(si) {
    this.mono = si;
    if (!this.somma1 || !this.ctx) return;
    const n = this.somma1, cambia = () => { n.channelCount = this.mono ? 1 : 2; if (this.ctx) verso(n.gain, 1, this.ctx.currentTime, false); };
    clearTimeout(this.#attesaMono);
    if (!this.suona) { cambia(); return; }
    verso(n.gain, 0, this.ctx.currentTime, false); this.#attesaMono = setTimeout(cambia, 45);
  }
  #attesaMono = 0;

  // ---------------------------------------------------------------- per i disegni
  catenaDi(chi) { return chi === "master" ? this.master : this.bus?.[chi]?.catena ?? this.tracce.get(Number(chi))?.catena; }
  /** Lo spettro si legge sul canale scelto, dopo l'equalizzatore e prima della dinamica. */
  guarda(chi) { this.scelto = chi; this.agganciaSpettro(); }
  agganciaSpettro() {
    const c = this.tracce.size || this.master ? this.catenaDi(this.scelto) : null;
    if (this.#spiata) try { this.#spiata.disconnect(this.spettro); } catch { /* già staccata ricollegando */ }
    this.#spiata = c?.spia ?? null;
    this.#spiata?.connect(this.spettro);
  }
  #spiata = null;
  /** LUFS degli ultimi 3 secondi (prima del volume d'ascolto); null in silenzio. */
  volumeBreve() {
    if (this.breve.length < 12) return null;
    return inLufs(media(this.breve));
  }
  /** LUFS da quando si è premuto Ascolta, con le soglie di BS.1770 (-70 assoluta, -10 relativa); null se non c'è ancora niente. */
  volumeIntero() {
    const forti = this.blocchi.filter((x) => x > 1.172e-7);
    if (!forti.length) return null;
    const soglia = media(forti) / 10;
    return inLufs(media(forti.filter((x) => x > soglia)));
  }
  chiudi() { this.#taglia?.abort(); clearTimeout(this.#sospendi); clearTimeout(this.#riv); this.ferma(); this.buffer.clear(); this.ctx?.close(); this.ctx = null; this.tracce.clear(); }
  #di(nome, detail) { this.dispatchEvent(new CustomEvent(nome, { detail })); }
}
