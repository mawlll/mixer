// La curva di saturazione senza sovracampionamento: serve solo a controllare i vettori delle formule (motore/FORMULE.md).
import { Biquad, lin } from "../../pannello/statici/js/audio/dinamica.js";
export class Saturazione {
  constructor(p) { this.p = p; this.f = new Biquad("passa_alto", 10); }
  passa(canali, n) {
    const { tipo, mix, drive_db } = this.p, g = lin(drive_db), t = Math.tanh(0.2);
    for (let i = 0; i < n; i++) canali.forEach((c, k) => {
      const x = c[i], s = tipo === "nastro" ? Math.tanh(g * x) / g : tipo === "morbida" ? x / (1 + Math.abs(g * x)) : this.f.uno((Math.tanh(g * x + 0.2) - t) / (g * (1 - t * t)), k);
      c[i] = mix * s + (1 - mix) * x;
    });
  }
}
