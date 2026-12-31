// Ascolto A/B: più voci sincronizzate al campione sullo stesso tratto, portate allo stesso volume percepito.
import { byte } from "../api.js";
import { lufs } from "./dinamica.js";

const FS = 48000;
export const GIUNTA_S = 0.01;          // audio di prima dell'inizio: serve a chiudere il ciclo senza schiocco

/** Separa i 10 ms chiesti in più davanti: restano il tratto vero e la sua testa. */
export function stacca(ctx, b) {
  const n = Math.round(GIUNTA_S * b.sampleRate), buffer = ctx.createBuffer(b.numberOfChannels, b.length - n, b.sampleRate), testa = [];
  for (let c = 0; c < b.numberOfChannels; c++) { const x = b.getChannelData(c); testa.push(x.slice(0, n)); buffer.copyToChannel(x.subarray(n), c); }
  return { buffer, testa };
}
/** Chiude il ciclo di `n` campioni sul posto: la fine scivola in quello che precede l'inizio; senza testa, 3 ms di rampa ai due capi.
    Torna la funzione che rimette i campioni com'erano. */
export function cuci(b, testa, n = b.length) {
  const m = Math.min(testa ? testa[0].length : Math.round(0.003 * b.sampleRate), n >> 1), prima = [];
  for (let c = 0; c < b.numberOfChannels; c++) {
    const x = b.getChannelData(c), t = testa?.[c];
    prima.push([x.slice(0, m), x.slice(n - m, n)]);
    for (let i = 0; i < m; i++) {
      const k = (i + 1) / m;
      x[n - m + i] = x[n - m + i] * (1 - k) + (t ? t[t.length - m + i] * k : 0);
      if (!t) x[i] *= i / m;
    }
  }
  return () => prima.forEach(([x, y], c) => { b.copyToChannel(x, c); b.copyToChannel(y, c, n - m); });
}

/** Un tratto di un WAV PCM 16/24 o float 32 senza scaricare il file intero: prima l'intestazione, poi solo i byte che servono. */
export async function trattoWav(via, da, a, segnale) {
  const testa = new DataView(await byte(via, { segnale, intervallo: [0, 4095] })), nome = (p) => String.fromCharCode(...[0, 1, 2, 3].map((i) => testa.getUint8(p + i)));
  if (!["RIFF", "RF64"].includes(nome(0)) || nome(8) !== "WAVE") throw new Error("Il file della resa non è un WAV");
  let p = 12, f = null;
  while (p + 8 <= testa.byteLength && nome(p) !== "data") {
    if (nome(p) === "fmt ") f = { tipo: testa.getUint16(p + 8, true), canali: testa.getUint16(p + 10, true), fs: testa.getUint32(p + 12, true), bit: testa.getUint16(p + 22, true), sotto: testa.getUint32(p + 4, true) >= 26 ? testa.getUint16(p + 32, true) : 0 };
    const n = testa.getUint32(p + 4, true);
    p += 8 + n + (n & 1);
  }
  if (!f || p + 8 > testa.byteLength) throw new Error("L'intestazione della resa non si legge");
  const inizio = p + 8, passo = f.canali * f.bit / 8, lungo = testa.getUint32(p + 4, true), tutti = lungo === 0xffffffff ? Infinity : Math.floor(lungo / passo);
  const primo = Math.round(da * f.fs), n = Math.min(tutti, Math.round(a * f.fs)) - primo;
  if (n <= 0) throw new Error("La resa è più corta del tratto scelto");
  const d = new DataView(await byte(via, { segnale, intervallo: [inizio + primo * passo, inizio + (primo + n) * passo - 1] })), decimale = (f.tipo === 0xfffe ? f.sotto : f.tipo) === 3;
  const leggi = decimale ? (o) => d.getFloat32(o, true) : f.bit === 24 ? (o) => ((d.getInt8(o + 2) << 16) | d.getUint16(o, true)) / 8388608 : (o) => d.getInt16(o, true) / 32768;
  const m = Math.floor(d.byteLength / passo), canali = Array.from({ length: f.canali }, () => new Float32Array(m));
  for (let i = 0, o = 0; i < m; i++) for (let c = 0; c < f.canali; c++, o += f.bit / 8) canali[c][i] = leggi(o);
  return { canali, fs: f.fs };
}

/** Quello che il mix ha cambiato: mix meno originale, campione per campione, col mix portato al volume percepito dell'originale. */
export function sottrai(ctx, mix, base) {
  const x = mix.buffer, y = base.buffer;
  if (x.sampleRate !== y.sampleRate) throw new Error("Mix e originale hanno frequenze diverse: la differenza non si può fare");
  const g = mix.lufs === null || base.lufs === null ? 1 : 10 ** ((base.lufs - mix.lufs) / 20), nc = Math.max(x.numberOfChannels, y.numberOfChannels), n = Math.min(x.length, y.length);
  const meno = (p, q, l) => { const d = new Float32Array(l); for (let i = 0; i < l; i++) d[i] = p[i] * g - q[i]; return d; }, di = (l, c) => l[Math.min(c, l.length - 1)];
  const canali = (b) => Array.from({ length: b.numberOfChannels }, (_, c) => b.getChannelData(c)), cx = canali(x), cy = canali(y), buffer = ctx.createBuffer(nc, n, x.sampleRate);
  for (let c = 0; c < nc; c++) buffer.copyToChannel(meno(di(cx, c), di(cy, c), n), c);
  const testa = mix.testa && base.testa && Array.from({ length: nc }, (_, c) => meno(di(mix.testa, c), di(base.testa, c), Math.min(mix.testa[0].length, base.testa[0].length)));
  return { buffer, testa };
}
function misura(b) {
  const canali = Array.from({ length: b.numberOfChannels }, (_, c) => b.getChannelData(c));
  let picco = 0;
  for (const c of canali) for (let i = 0; i < c.length; i++) { const x = Math.abs(c[i]); if (x > picco) picco = x; }
  return { lufs: lufs(canali), piccoDb: 20 * Math.log10(picco || 1e-8) };
}

export class Confronto extends EventTarget {
  voci = []; suona = false; attuale = null; pari = true; da = 0; a = 0; carico = false;
  #taglia = null; #t0 = 0; #scarto = 0; #volume = 1;

  /** voci: [{chiave, carica(ctx, da, a, segnale) -> AudioBuffer}], oppure [{chiave, meno: [mix, originale]}] = la differenza fra due voci che stanno prima.
      Si scaricano solo quelle che mancano. */
  async prepara(voci, da, a) {
    const nuovo = da !== this.da || a !== this.a, stava = this.suona, vecchie = new Map(nuovo ? [] : this.voci.map((v) => [v.chiave, v]));
    const uguali = !nuovo && voci.length === this.voci.length && voci.every((v) => vecchie.has(v.chiave));
    if (uguali && !this.carico) return;
    this.#taglia?.abort();
    const { signal } = (this.#taglia = new AbortController());
    this.ferma(); if (nuovo) this.#scarto = 0;
    this.da = da; this.a = a; this.carico = true;
    const eraDifferenza = !!this.voci.find((v) => v.chiave === this.attuale)?.meno, pronte = voci.map((v) => vecchie.get(v.chiave) ?? { ...v });
    this.voci = pronte;
    this.ctx ??= new AudioContext({ sampleRate: FS, latencyHint: "interactive" });
    if (!this.uscita) { this.uscita = new GainNode(this.ctx, { gain: this.#volume }); this.uscita.connect(this.ctx.destination); }
    this.#di();
    for (const v of pronte) {
      if (v.buffer) continue;
      v.errore = null;
      try {
        if (v.meno) {
          const [mix, base] = v.meno.map((k) => pronte.find((x) => x.chiave === k));
          if (!mix?.buffer || !base?.buffer) throw new Error("Manca una delle due voci da sottrarre");
          for (const x of [mix, base]) { x.scuci?.(); x.scuci = x.giro = null; }      // la giunta del ciclo non deve finire nella differenza
          const d = sottrai(this.ctx, mix, base);
          Object.assign(v, d, misura(d.buffer));
          this.#di();
          continue;
        }
        const prima = da >= GIUNTA_S, b = await v.carica(this.ctx, prima ? da - GIUNTA_S : da, a, signal);
        if (signal.aborted) return;
        const misure = misura(b);
        Object.assign(v, prima ? stacca(this.ctx, b) : { buffer: b }, misure);
      } catch (e) { if (signal.aborted) return; v.errore = e.message; }
      this.#di();
      await new Promise((f) => setTimeout(f));            // un respiro all'interfaccia fra una voce e l'altra
    }
    this.carico = false;
    this.#pareggia();
    if (!pronte.some((v) => v.chiave === this.attuale && v.buffer)) this.attuale = (eraDifferenza && pronte.find((v) => v.meno && v.buffer) || pronte.find((v) => v.buffer && !v.meno))?.chiave ?? null;
    this.#di();
    if (stava) this.avvia();
  }
  /** Il volume comune più alto a cui nessuna voce supera il fondo scala, mai sopra -14 LUFS.
      La differenza non si pareggia: segue l'originale, così se il mix ha cambiato poco si sente piano. */
  #pareggia() {
    const base = (x) => (x.meno ? this.voci.find((y) => y.chiave === x.meno[1]) : x)?.lufs ?? null;
    const v = this.voci.filter((x) => x.buffer && base(x) !== null), meta = Math.min(-14, ...v.map((x) => base(x) - 0.3 - x.piccoDb));
    for (const x of this.voci) x.correzione = base(x) === null ? 0 : meta - base(x);
    this.meta = v.length ? meta : null;
  }
  #livello(v) { return v.chiave === this.attuale ? 10 ** ((this.pari ? v.correzione ?? 0 : v.meno ? Math.min(0, -0.3 - v.piccoDb) : 0) / 20) : 0; }
  avvia() {
    const vive = this.voci.filter((v) => v.buffer);
    if (!vive.length || this.suona) return;
    this.ctx.resume();
    this.suona = true;
    const via = this.ctx.currentTime + 0.05;
    this.ciclo = Math.min(...vive.map((v) => v.buffer.duration));
    this.#t0 = via - (this.#scarto % this.ciclo);
    for (const v of vive) {
      if (v.giro !== this.ciclo) { v.scuci?.(); v.scuci = cuci(v.buffer, v.testa, Math.round(this.ciclo * v.buffer.sampleRate)); v.giro = this.ciclo; }
      v.g = new GainNode(this.ctx, { gain: this.#livello(v) });
      v.s = new AudioBufferSourceNode(this.ctx, { buffer: v.buffer, loop: true, loopStart: 0, loopEnd: this.ciclo });
      v.s.connect(v.g).connect(this.uscita);
      v.s.start(via, this.#scarto % this.ciclo);
    }
    this.#di();
  }
  ferma() {
    if (!this.suona) return;
    this.#scarto = this.posizione() - this.da; this.suona = false;
    for (const v of this.voci) if (v.s) { v.g.gain.setTargetAtTime(0, this.ctx.currentTime, 0.005); v.s.stop(this.ctx.currentTime + 0.04); v.s = v.g = null; }
    this.#di();
  }
  scegli(chiave) { if (!this.voci.some((v) => v.chiave === chiave && v.buffer)) return; this.attuale = chiave; this.#passa(); this.#di(); }
  volumePari(si) { this.pari = si; this.#passa(); this.#di(); }
  #passa() { if (this.suona) for (const v of this.voci) v.g?.gain.setTargetAtTime(this.#livello(v), this.ctx.currentTime, 0.004); }
  volume(v) { this.#volume = v; this.uscita?.gain.setTargetAtTime(v, this.ctx.currentTime, 0.01); }
  vai(t) { const s = this.suona; this.ferma(); this.#scarto = Math.max(0, t - this.da); if (s) this.avvia(); this.#di(); }
  posizione() { if (!this.suona) return this.da + this.#scarto; const t = this.ctx.currentTime - (this.ctx.outputLatency || 0) - this.#t0; return this.da + ((t % this.ciclo) + this.ciclo) % this.ciclo; }
  chiudi() { this.#taglia?.abort(); this.ferma(); this.ctx?.close(); this.voci = []; }
  #di() { this.dispatchEvent(new Event("stato")); }
}
