# Formule della catena, passo per passo

Per chi riscrive gli effetti in AudioWorklet. Il motore (`motore/effetti.py`) fa gli stessi passi, nello stesso ordine.
Completa `INTERFACCE.md` §2: dove quello è breve, qui c'è il dettaglio che decide l'ultimo decimale.
Prove: `tests/vettori/*.json` (formato in fondo). `tests/vettori/genera.py` è la stessa cosa scritta in Python semplice, un campione per volta: si legge accanto a questo file.

## Regole comuni
- `fs = 48000`. Conti in doppia precisione (i numeri di JS lo sono già); solo l'uscita si scrive nei Float32Array.
- `x[c]` = campione del canale `c`, 1 o 2 canali. `dB(a) = 20*log10(max(a, 1e-8))` (quindi mai sotto -160). `lin(d) = 10^(d/20)`.
- `coef(ms) = exp(-1/(ms*0.001*fs))`.
- **Collegato**: un rivelatore solo, `a = max(|x[0]|, |x[1]|)`. Lo stesso guadagno va su tutti i canali.
- **Lo stato sopravvive fra un blocco di 128 campioni e il successivo.** Si azzera solo quando ricomincia il tratto.
- Processore spento (`attivo=false`) = campioni passati intatti. Riaccenderlo = stato iniziale.
- I parametri si leggono una volta per blocco. Se cambiano, lo stato (`R`, `g`, `inv`, filtri) NON si azzera.
- `log10`/`exp`/`pow` di JS e Python possono differire all'ultima cifra: per questo la tolleranza dei vettori non è zero.

## Biquad (solo dove serve dentro un worklet: rivelatore del compressore, de-esser, valvola, S del «mono sotto»)
Coefficienti RBJ con `a0 = 1` (come `comune/filtri.py`). Passa alto, `w = 2π f/fs`, `C = cos w`, `alfa = sin w/(2q)`, `a0 = 1+alfa`:
`b0 = (1+C)/2/a0`, `b1 = -(1+C)/a0`, `b2 = b0`, `a1 = -2C/a0`, `a2 = (1-alfa)/a0`. Per 12 dB/ottava `q = sqrt(0.5)`.
Forma II trasposta, uno stato `z1, z2` (inizio 0) **per canale**:
```
y  = b0*x + z1
z1 = b1*x - a1*y + z2
z2 = b2*x - a2*y
```
In JS conviene azzerare `z1`/`z2` quando |z| < 1e-30: i numeri minuscoli rallentano molto il processore.

## 1. Compressore
Costanti: `s = 1 - 1/rapporto`, `k = ginocchio_db`, `ca = coef(attacco_ms)`, `cr = coef(rilascio_ms)`. Stato: `R = 0` (riduzione in dB, sempre >= 0).
```
v[c] = ascolta_da_hz > 0 ? passa_alto(x[c]) : x[c]     // RBJ 12 dB/ottava, q = sqrt(0.5), stato per canale
a = max(|v[c]|)
o = dB(a) - soglia_db
se 2*o <= -k:        r = 0
altrimenti se 2*o < k:  r = s * (o + k/2)^2 / (2*k)      // con k = 0 qui non si entra mai: niente divisione per zero
altrimenti:          r = s * o
R = r + (R - r) * (r > R ? ca : cr)                    // il confronto usa R vecchio
g = lin(trucco_db - R)
y[c] = x[c] * (mix*g + 1 - mix)
```
- `ascolta_da_hz` filtra solo quello che il rivelatore sente: la riduzione vale sul segnale intero, bassi compresi. `0` o campo mancante = spento, conti di sempre. Riaccenderlo da `0` = stato del filtro iniziale. Serve su bus e master: la cassa non abbassa tutto il resto.
- `R` si aggiorna PRIMA di usarlo: agisce sullo stesso campione. Nessun anticipo.
- Il recupero vale solo sulla parte trattata: con `mix = 0` esce l'originale.
- Misuratore di riduzione: il massimo di `R` nel blocco.
- Curva statica da disegnare: `uscita_dB = ingresso_dB - r(ingresso_dB) + trucco_db` (con `mix = 1`).
- Il rivelatore segue il singolo campione, non l'RMS: su un seno `R` oscilla dentro il ciclo e con attacco lento si ferma sotto il valore statico. È voluto; la curva statica esatta si ha su un segnale costante.

## 2. Gate
Costanti: `H = round(tenuta_ms*48)`, `ci = coef(10)`, `ca = coef(attacco_ms)`, `cr = coef(rilascio_ms)`.
Stato: `inv = 0`, `aperto = false`, `conta = 0`, `g = -riduzione_db` (guadagno in dB: parte chiuso).
```
a   = max(|x[c]|)
inv = max(a, inv*ci)
d   = dB(inv)
se d > soglia_db:                 aperto = true;  conta = H
altrimenti se aperto:
    se d >= soglia_db - 3:        conta = H            // zona di isteresi: resta aperto, la tenuta riparte
    altrimenti se conta > 0:      conta = conta - 1
    altrimenti:                   aperto = false
ob = aperto ? 0 : -riduzione_db
g  = ob + (g - ob) * (ob > g ? ca : cr)
y[c] = x[c] * lin(g)
```
`attacco` = apertura, `rilascio` = chiusura. L'inviluppo `inv` scende di circa 0,87 dB per ms: si somma alla tenuta.
Per arrotondare: `Math.round` (le mezze unità vanno in su; il motore usa `floor(v+0.5)`).

## 3. De-esser
Costanti: passa alto RBJ 12 dB/ottava (`q = sqrt(0.5)`) a `freq`; `ca = coef(1)`, `cr = coef(60)`. `t = tan(π freq/fs)`, `b = 1/(1+t)`, `d = (t-1)/(t+1)`. Stato: `R = 0`, `z1,z2` e `z = 0` per canale.
```
alta[c] = passa_alto(x[c])
a = max(|alta[c]|)
o = max(0, dB(a) - soglia_db)
r = min(max_db, 0.75*o)
R = r + (R - r) * (r > R ? ca : cr)
h = b*x[c] + z[c];  z[c] = -b*x[c] - d*h        # passa alto del primo ordine: x - h è il passa basso gemello, in fase
y[c] = (x[c] - h) + h*lin(-R)
```
La soglia si confronta con la sola banda alta, non col segnale intero.
Riduzione che si sente alla frequenza `f`, con `w = tan(πf/fs)/t`: `10*log10((1 + w²*lin(-R)²)/(1 + w²))`: metà strada a `freq`, piena ben sopra, mai un aumento. Con `freq` 5000 e `R` 6 dB: 2,0 dB a 5 kHz, 3,9 a 9 kHz, 4,8 a 12 kHz, 5,8 a 18 kHz. Il misuratore mostra `R`.

## 4. Saturazione
`g = lin(drive_db)`. Guadagno 1 per i segnali piccoli: spingere cambia timbro e schiaccia i picchi, non alza il volume.
```
nastro :  s = tanh(g*x)/g
morbida:  s = x/(1 + |g*x|)
valvola:  t = tanh(0.2);  s = (tanh(g*x + 0.2) - t) / (g*(1 - t*t));   poi s = passa_alto(s), RBJ 10 Hz, q = sqrt(0.5), stato per canale
y = mix*s + (1 - mix)*x
```
- Con `drive_db = 0` la curva c'è comunque (`g = 1`): non è un passaggio trasparente, per quello c'è `attivo`.
- I vettori di `genera.py` contengono proprio questo, alla frequenza di lavoro.
- **Motore e anteprima** (`audio/finale.js`): la parte curva passa da un sovracampionamento 4x a fase lineare: `s = x + giu4(f(su4(x)) - su4(x))`, con ritardo compensato, poi il passa alto della valvola. Nel browser sono 40 campioni: chi non satura aspetta lo stesso tanto, o le tracce andrebbero fuori tempo.

## 5. Larghezza (solo 2 canali; mono = invariato)
```
M = (L + R)/2
S = (L - R)/2 * larghezza
L = M + S
R = M - S
```
`1` = invariato (si salta), `0` = mono. **Mono sotto** (solo master, dopo la larghezza): `S` passa da due passa alto a `mono_sotto_hz` in fila, `q = 0.5411961001461969` e `1.3065629648763764`; `M` non si tocca; `0` = spento.

## 6. Pan (uscita sempre a 2 canali), uguale a StereoPannerNode
```
ingresso mono:    x = (p + 1)/2;   L = m*cos(x*π/2);        R = m*sin(x*π/2)          // -3,01 dB per lato al centro
stereo, p <= 0:   x = p + 1;       L = L + R*cos(x*π/2);    R = R*sin(x*π/2)
stereo, p > 0:    x = p;           R = R + L*sin(x*π/2);    L = L*cos(x*π/2)          // R usa la L vecchia
```
Stereo con `p = 0` = invariato, esattamente (il motore salta il calcolo).

## 7. Volume e automazione
`db(t) = gain_db + automazione(t)`, `t` = secondi dall'inizio del BRANO (non del tratto in ciclo). Fra due punti: retta **in dB**; prima del primo e dopo l'ultimo: il valore di quel punto; elenco vuoto: 0.
`guadagno = db <= -60 ? 0 : lin(db)`. Vale lo stesso per mandate e livelli: `-60` o meno = zero.
Attenzione: le rampe `linearRampToValueAtTime` di un GainNode sono rette nell'ampiezza, non in dB. Usare `setValueCurveAtTime` con la curva già calcolata, o applicarla in un worklet.

## 8. Riverbero, eco
Formule complete in `INTERFACCE.md` §2. Dettagli:
- I primi valori di `mulberry32`, seme 1: `0.6270739405881613, 0.002735721180215478, 0.5274470399599522`; seme 2: `0.7342509443406016`.
- `passa_basso(q=sqrt(0.5))` a `smorzamento_hz` e passa alto finale a `hpf_hz`: biquad RBJ, stato 0, sull'intero impulso.
- Ordine: decadimento, attacco della sala o colpi della stanza (`+=`, dopo il decadimento; un colpo oltre la fine dell'impulso si salta), passa alto, divisione per la radice dell'energia (per canale), zeri del predelay.
- Eco, un campione `n`: si leggono `wL[n-D]`, `wR[n-D]`, si filtrano (stato per canale) e si ha `eL, eR`; poi si scrivono `wL[n]`, `wR[n]`. Uscita `eL, eR` per il livello.

## 9. Banda che si muove (`din_db` diverso da 0)
`zona` = quello che la banda prende: passa banda a guadagno 1 per la campana, passa basso o alto del PRIMO ordine per gli scaffali (sommati ridanno il segnale). Rivelatore collegato fra i canali sulla `zona`:
`o = dB(a) - soglia`, `r = o <= 0 ? 0 : min(|din_db|, 0.75*o)`, smussato come nel compressore, attacco `max(5, 1000/freq)` ms, rilascio 120 ms. `g = lin(segno(din_db)*R)`, `y = x + (g-1)*zona`. Sta dopo le bande ferme.

## 10. Limiter a bande
Due passa basso a fase lineare, ognuno quattro medie mobili in fila: da 61 campioni (circa 250 Hz) e da 4 (circa 4 kHz). Gravi = il primo, medi = secondo meno primo, acuti = segnale meno secondo. Sommate ridanno il segnale esatto. Dove la somma passa il tetto scende la banda che fa il picco, le altre restano; poi passa comunque il limiter unico, che garantisce il tetto.

## Vettori di prova
`tests/vettori/motore/tutti.json` nasce dal motore vero (`genera_motore.py`): limiter, saturazione 4x, bande mobili, compressore comandato, somiglianza. Un campione ogni `passo`.

`tests/vettori/<effetto>_<caso>.json`:
```
{"effetto":"compressore","descrizione":"...","fs":48000,"parametri":{ blocco dello schema },
 "ingresso":[[canale 0],[canale 1]], "atteso":[[...],[...]], "tolleranza":1e-6}
```
- `effetto`: `compressore gate deesser saturazione larghezza mono_sotto pan volume eco impulso_riverbero`.
- `parametri` ha i nomi dello schema. Per `larghezza` `{"larghezza"}`, `mono_sotto` `{"mono_sotto_hz"}`, `pan` `{"pan"}`, `volume` `{"gain_db","automazione"}` (tempo 0 = primo campione).
- `impulso_riverbero` non ha `ingresso`: `atteso` è l'impulso intero, predelay compreso, senza `livello_db`.
- `eco`: l'atteso è lungo come l'ingresso e comprende `livello_db`.
- `saturazione`: senza sovracampionamento.
- Superato se ogni campione dista meno di `tolleranza` (assoluta). Provare dando i campioni a blocchi di 128: il risultato deve essere lo stesso.
