"""Separare una registrazione nelle sue parti (Demucs) e ricavare la voce per differenza (completo meno strumentale)."""
import math
import os
import random
from pathlib import Path

import numba
import numpy as np

from comune import percorsi, schema
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

from . import io_audio
from .io_audio import FS

FS_DEMUCS = 44100
MODELLO = {4: "htdemucs_ft", 6: "htdemucs_6s"}
NOMI = {"drums": "Batteria", "bass": "Basso", "vocals": "Voce", "other": "Altro", "guitar": "Chitarra", "piano": "Tastiera"}
RAM_MB = 3000                   # memoria chiesta al semaforo: il lavoro va a pezzi, la durata del brano non conta
BLOCCO_S, MARGINE_S, INCROCIO_S = 60.0, 3.0, 1.0


def _db(x: float) -> float:
    return 20 * math.log10(max(x, 1e-8))


# ------------------------------------------------------------------------------ Demucs
def separa(ingresso: Path, cartella: Path, parti: int = 4, qualita: str = "normale", *, avanza: Avanza = muto) -> list[dict]:
    """Scrive in `cartella` un WAV float32 48 kHz per parte, lungo quanto l'ingresso (mono se l'ingresso è mono).
    Torna [{"file", "nome", "ruolo", "dettagli": {"separazione": {"modello", "residuo_db"}}}].

    Il brano passa a blocchi di 60 s con 3 s di contesto per lato e un secondo di incrocio: memoria costante e
    nessuna giuntura. `qualita="alta"` = media di due passate spostate nel tempo, il doppio del tempo.
    `residuo_db` = quanto la somma delle parti si scosta dall'originale (più basso è, meglio è)."""
    avanza(0.0, "carico il modello")
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    torch.set_num_threads(int(os.environ.get("OMP_NUM_THREADS") or min(12, os.cpu_count() or 1)))
    modello = get_model(MODELLO[parti], repo=percorsi.MODELLI / "demucs")
    modello.eval()

    x = io_audio.leggi(ingresso)
    lungo, canali = x.shape
    if not lungo or io_audio.picco(x) < 1e-5:
        raise ErroreLavoro("la traccia è muta: non c'è niente da separare")
    cartella.mkdir(parents=True, exist_ok=True)
    # brano lungo: sullo stesso disco stanno anche le parti grezze e gli array d'appoggio. Meglio dirlo ora che dopo ore
    io_audio.spazio_libero(cartella, (parti + (4 if x.nbytes >= io_audio.GRANDE else 1)) * x.nbytes)
    avanza(0.01, "separo le parti")
    y = io_audio.ricampiona(x, FS, FS_DEMUCS)
    # stessa normalizzazione per tutto il brano, come fa Demucs: a blocchi darebbe scalini di livello
    medio = io_audio.mono(y)
    centro, scala = float(medio.mean()), _scarto(medio) + 1e-8
    if scala < 1e-6:            # mono in controfase: la somma è zero ma il suono c'è
        scala = _scarto(y) + 1e-8
    del medio

    n = len(y)
    blocco, margine, mezzo = round(BLOCCO_S * FS_DEMUCS), round(MARGINE_S * FS_DEMUCS), round(INCROCIO_S * FS_DEMUCS / 2)
    confini = list(range(0, n, blocco)) + [n]
    if len(confini) > 2 and n - confini[-2] < blocco // 4:      # un avanzo corto si unisce all'ultimo blocco
        del confini[-2]
    sorgenti = list(modello.sources)
    file = [cartella / f"{s}.wav" for s in sorgenti]
    grezzi = [cartella / f".{s}.44100.f32" for s in sorgenti]
    passate = 2 if qualita == "alta" else 0
    segmento = float(getattr(modello, "max_allowed_segment", 7.8))
    random.seed(1)              # le passate spostate sono casuali: stesso ingresso, stesso risultato
    coda = None                 # la parte finale del blocco prima, da incrociare
    try:
        aperti = [open(g, "wb") for g in grezzi]
        try:
            for k, (da, a) in enumerate(zip(confini, confini[1:])):
                primo, ultimo = max(0, da - mezzo - margine), min(n, a + mezzo + margine)
                passo = fetta(avanza, 0.02 + 0.88 * da / n, 0.02 + 0.88 * a / n)

                def segui(d: dict, lungo_blocco: int = ultimo - primo, passo: Avanza = passo) -> None:
                    dentro = min(1.0, (d["segment_offset"] + (d["state"] == "end") * segmento * 0.75 * FS_DEMUCS) / lungo_blocco)
                    giri = max(1, passate)
                    passo((d["model_idx_in_bag"] + (d["shift_idx"] + dentro) / giri) / d["models"], "separo le parti")

                mix = torch.from_numpy(((y[primo:ultimo] - centro) / scala).T.copy())
                if canali == 1:
                    mix = mix.expand(2, -1).clone()
                with torch.no_grad():
                    uscita = apply_model(modello, mix[None], shifts=passate, overlap=0.25, device="cpu", callback=segui)[0]
                uscita = (uscita.numpy() * scala + centro / len(sorgenti)).astype(np.float32)
                if canali == 1:
                    uscita = uscita.mean(axis=1, keepdims=True)
                inizio = da - mezzo if k else da
                fine = a + mezzo if a < n else a
                uscita = uscita[..., inizio - primo:fine - primo].transpose(0, 2, 1)       # [parte][campione][canale]
                if coda is not None:
                    peso = ((np.arange(2 * mezzo) + 0.5) / (2 * mezzo)).astype(np.float32)[None, :, None]
                    uscita[:, :2 * mezzo] = uscita[:, :2 * mezzo] * peso + coda * (1 - peso)
                taglio = uscita.shape[1] - (2 * mezzo if a < n else 0)
                coda = uscita[:, taglio:].copy()
                for f, parte in zip(aperti, uscita):
                    f.write(np.ascontiguousarray(parte[:taglio]).tobytes())
                del mix, uscita
        finally:
            for f in aperti:
                f.close()
        del y, modello

        # a 48 kHz, una parte per volta, sottraendola dall'originale: quello che resta è il residuo
        resto = io_audio.copia(x)
        for i, (g, f) in enumerate(zip(grezzi, file)):
            avanza(0.91 + 0.08 * i / len(file), "scrivo le parti")
            parte = io_audio.ricampiona(np.asarray(np.memmap(g, np.float32, "r")).reshape(-1, canali), FS_DEMUCS, FS)
            if len(parte) < lungo:
                corta, parte = parte, io_audio.vuoto((lungo, canali))
                parte[:len(corta)] = corta
            parte = parte[:lungo]
            resto -= parte
            io_audio.scrivi(f, parte)
            g.unlink()
    finally:
        for g in grezzi:
            g.unlink(missing_ok=True)
    residuo = round(_db(_rms(resto)) - _db(_rms(x)), 1)
    avanza(1.0)
    return [{"file": f, "nome": NOMI[s], "ruolo": schema.RUOLO_DA_DEMUCS[s],
             "dettagli": {"separazione": {"modello": MODELLO[parti], "residuo_db": residuo}}} for f, s in zip(file, sorgenti)]


def _rms(x: np.ndarray) -> float:
    return math.sqrt(sum(float(np.square(x[i:i + 20 * FS], dtype=np.float64).sum()) for i in range(0, len(x), 20 * FS)) / x.size) if x.size else 0.0


def _scarto(x: np.ndarray) -> float:
    """Scarto quadratico medio; a pezzi quando il brano è lungo, per non farne una copia."""
    if x.nbytes < io_audio.GRANDE:
        return float(x.std())
    m = float(x.mean(dtype=np.float64))
    return math.sqrt(sum(float(np.square(x[i:i + 20 * FS] - m, dtype=np.float64).sum()) for i in range(0, len(x), 20 * FS)) / x.size)


# ------------------------------------------------------------------------------ completo meno strumentale
_FINESTRA = 1 << 17             # 2,7 s: tanta da distinguere lo stesso suono, poca da vedere la deriva
_CERCA = 4096                   # campioni attorno allo scarto grezzo
_MEZZI_PUNTI, _FASI = 24, 512
SOGLIA_CREDIBILE_DB = -15.0


@numba.njit(cache=True, parallel=True)
def _sposta(x, uscita, primo, scarto, pendenza, tavola):
    """uscita[n] = x interpolata in (primo+n)*(1+pendenza)+scarto. Seno finestrato di 48 punti."""
    lungo, canali = x.shape
    m, fasi = tavola.shape[1] // 2, tavola.shape[0] - 1
    for n in numba.prange(uscita.shape[0]):
        p = (primo + n) * (1.0 + pendenza) + scarto
        base = math.floor(p)
        f = (p - base) * fasi
        i = int(f)
        r = f - i
        for c in range(canali):
            s = 0.0
            for k in range(2 * m):
                j = base - m + 1 + k
                if 0 <= j < lungo:
                    s += x[j, c] * (tavola[i, k] * (1 - r) + tavola[i + 1, k] * r)
            uscita[n, c] = s


def _tavola() -> np.ndarray:
    frazioni = np.arange(_FASI + 1)[:, None] / _FASI
    t = np.arange(-_MEZZI_PUNTI + 1, _MEZZI_PUNTI + 1)[None] - frazioni
    finestra = np.i0(9.0 * np.sqrt(np.clip(1 - (t / _MEZZI_PUNTI) ** 2, 0, None))) / np.i0(9.0)
    h = np.sinc(t) * finestra
    return h / h.sum(axis=1, keepdims=True)


def _scarto_fine(c: np.ndarray, s: np.ndarray) -> tuple[float, float]:
    """Di quanti campioni (anche frazioni) lo stesso suono arriva dopo in `s` che in `c`, e quanto si somigliano (0..1).
    I due pezzi sono lunghi uguali."""
    n = len(c)
    w = np.hanning(n)
    C, S = np.fft.rfft(c * w), np.fft.rfft(s * w)
    X = S * np.conj(C)
    m = np.abs(X)
    if m.max() <= 0:
        return 0.0, 0.0
    # peso a metà fra correlazione semplice e a sola fase: picco stretto senza dar retta al rumore
    r = np.fft.irfft(X / np.sqrt(m + 1e-12 * m.max()), n)
    r = np.concatenate([r[-_CERCA:], r[:_CERCA + 1]])
    intero = int(np.abs(r).argmax()) - _CERCA
    # la frazione dalla pendenza della fase, dove c'è più energia, allargando la banda a poco a poco
    f = np.arange(len(X)) * 2 * np.pi / n
    segno = np.sign(r[intero + _CERCA]) or 1.0
    ritardo = float(intero)
    peso = np.sqrt(m)
    for banda_hz in (2000, 6000, 12000):
        k = slice(int(60 * n / FS), int(banda_hz * n / FS))
        fase = np.angle(X[k] * segno * np.exp(1j * f[k] * ritardo))
        p = peso[k] * (np.abs(fase) < 1.5)
        ritardo -= float(np.sum(p * f[k] * fase) / max(np.sum(p * f[k] ** 2), 1e-30))
    k = slice(int(60 * n / FS), int(6000 * n / FS))
    allineata = X[k] * np.exp(1j * f[k] * ritardo)
    somiglia = abs(float(np.sum(allineata.real))) / math.sqrt(float(np.sum(np.abs(C[k]) ** 2) * np.sum(np.abs(S[k]) ** 2)) + 1e-30)
    return ritardo, min(1.0, somiglia)


def _retta(t: np.ndarray, d: np.ndarray, peso: np.ndarray) -> tuple[float, float, np.ndarray]:
    """d = a + b*t senza farsi trascinare dai punti sbagliati (mediane, poi minimi quadrati sui buoni)."""
    i, j = np.triu_indices(len(t), 1)
    b = float(np.median((d[j] - d[i]) / (t[j] - t[i]))) if len(i) else 0.0
    a = float(np.median(d - b * t))
    for _ in range(3):
        buoni = np.abs(d - a - b * t) < 1.0
        if buoni.sum() < 3 or np.ptp(t[buoni]) <= 0:
            break
        b, a = (float(v) for v in np.polyfit(t[buoni], d[buoni], 1, w=peso[buoni]))
    return a, b, np.abs(d - a - b * t) < 1.0


def sottrai(completo: Path, strumentale: Path, uscita: Path, *, avanza: Avanza = muto) -> dict:
    """Scrive `completo - guadagno * strumentale` (float32), allineando lo strumentale al centesimo di campione.

    Torna {"credibile", "fiducia", "scarto_s", "deriva_ppm", "guadagno_db", "residuo_db", "testo"}. `residuo_db` è
    quanto resta dove la voce tace (o sotto la voce, fra 35 e 75 Hz): se lo strumentale è davvero lo stesso, lì non resta quasi niente.
    Se non è credibile il file si scrive lo stesso, ma `testo` lo dice."""
    from . import allinea
    c, s = io_audio.leggi(completo), io_audio.leggi(strumentale)
    if min(len(c), len(s)) < 2 * FS:
        raise ErroreLavoro("le tracce sono troppo corte: servono almeno 2 secondi")
    if min(io_audio.picco(c), io_audio.picco(s)) < 1e-5:
        raise ErroreLavoro("una delle due tracce è muta")
    if c.shape[1] != s.shape[1]:
        c, s = (_doppia(v) if v.shape[1] == 1 else v for v in (c, s))
    io_audio.spazio_libero(uscita.parent, c.nbytes)

    avanza(0.02, "allineo le due tracce")
    mc, ms = io_audio.mono(c), io_audio.mono(s)
    grezzo = allinea.trova_scarto(c, s)
    avanza(0.25, "allineo le due tracce")
    n = min(_FINESTRA, len(c) // 2)
    centri = np.unique(np.linspace(0, len(c) - n, 60 if len(c) > 4 * n else 12).astype(np.int64))
    forte = _rms(mc)

    def misura(scarto: float, pendenza: float, banda: tuple[float, float]):
        t, d, q = [], [], []
        for i, inizio in enumerate(centri):
            avanza(banda[0] + (banda[1] - banda[0]) * i / len(centri), "allineo le due tracce")
            atteso = scarto + pendenza * (inizio + n / 2)
            primo = int(inizio) + round(atteso)
            if primo < 0 or primo + n > len(ms):
                continue
            pezzo = mc[inizio:inizio + n]
            if _rms(pezzo) < 0.05 * forte:
                continue
            r, somiglia = _scarto_fine(pezzo, ms[primo:primo + n])
            t.append(inizio + n / 2)
            d.append(round(atteso) + r)
            q.append(somiglia)
        return np.array(t), np.array(d), np.array(q)

    # deriva: 1 ppm su 4 minuti sono già 11 campioni, quindi si rimisura attorno alla prima stima
    a, b = grezzo["scarto_s"] * FS, grezzo["deriva_ppm"] * 1e-6
    prove = [(a, b)] + ([(0.0, 0.0)] if abs(a) > 1 else [])     # già allineate dal ritaglio: vale la pena guardare anche lì
    t, d, q = max((misura(x, y, (0.25 + 0.1 * i, 0.35 + 0.1 * i)) for i, (x, y) in enumerate(prove)),
                  key=lambda m: float(np.median(m[2])) if len(m[2]) else -1.0)
    coerenza = 0.0
    if len(t) >= 2:
        a, b, buoni = _retta(t, d, q)
        t, d, q = misura(a, b, (0.45, 0.55))
        if len(t) >= 2:
            a, b, buoni = _retta(t, d, q)
        coerenza = float(buoni.mean())
    elif len(t) == 1:
        a, b, coerenza = float(d[0]), 0.0, 1.0
    if abs(b) * len(c) < 0.05:          # meno di un ventesimo di campione su tutto il brano: nessuna deriva
        a, b = a + b * len(c) / 2, 0.0
    if b == 0.0 and abs(a - round(a)) < 0.02:
        a = float(round(a))

    # guadagno: mediana su pezzi da mezzo secondo (la voce non c'entra con lo strumentale, sposta ma non trascina)
    tavola = _tavola()

    def spostato(primo: int, quanti: int) -> np.ndarray:
        fuori = np.empty((quanti, s.shape[1]), np.float32)
        _sposta(s, fuori, primo, a, b, tavola)
        return fuori

    mezzo_s, decimo = FS // 2, FS // 10
    guadagni, pesi = [], []
    for primo in range(0, len(c), 20 * FS):
        avanza(0.55 + 0.15 * primo / len(c), "misuro il livello")
        x = c[primo:primo + 20 * FS]
        y = spostato(primo, len(x))
        k = len(x) // mezzo_s
        if k:
            xx, yy = (v[:k * mezzo_s].reshape(k, -1).astype(np.float64) for v in (x, y))
            e = (yy * yy).sum(axis=1)
            vivi = e > 1e-6 * yy.shape[1]
            guadagni.extend((xx * yy).sum(axis=1)[vivi] / e[vivi])
            pesi.extend(e[vivi])
    g = _mediana_pesata(np.array(guadagni), np.array(pesi)) if guadagni else 1.0

    # sottrazione, e quanto resta: a decimi di secondo dappertutto, e nei bassi dove la voce non arriva
    from scipy.signal import butter, sosfilt
    basso = butter(4, (35, 75), "bandpass", fs=FS, output="sos")
    stati = [np.zeros((basso.shape[0], 2, c.shape[1])) for _ in range(2)]
    prima, dopo, bassi = [], [], [0.0, 0.0]
    with io_audio.Scrittore(uscita, c.shape[1], attesi=len(c)) as f:
        for primo in range(0, len(c), 20 * FS):
            avanza(0.7 + 0.28 * primo / len(c), "sottraggo lo strumentale")
            x = c[primo:primo + 20 * FS]
            v = x - np.float32(g) * spostato(primo, len(x))
            f.scrivi(v)
            for i, w in enumerate((x, v)):
                z, stati[i] = sosfilt(basso, w, axis=0, zi=stati[i])
                bassi[i] += float(np.square(z).sum())
            k = len(x) // decimo
            for lista, w in ((prima, x), (dopo, v)):
                lista.extend(np.square(w[:k * decimo].reshape(k, -1), dtype=np.float64).mean(axis=1))
    prima, dopo = np.array(prima), np.array(dopo)
    vivi = prima > 1e-4 * prima.max()                   # 40 dB sotto il punto più forte: silenzio, non dice niente
    scarti = 10 * np.log10(np.maximum(dopo[vivi], 1e-16) / prima[vivi])
    residuo = float(np.percentile(scarti, 10))
    if bassi[0] > 1e-3 * float(prima.sum()) * decimo * c.shape[1]:      # i bassi contano solo se ci sono davvero
        residuo = min(residuo, 10 * math.log10(max(bassi[1], 1e-16) / bassi[0]))
    residuo = max(-120.0, residuo)

    credibile = residuo <= SOGLIA_CREDIBILE_DB and coerenza >= 0.5
    fiducia = min(1.0, max(0.0, (-residuo - 6) / 24)) * min(1.0, 0.3 + 0.7 * coerenza)
    meno = f"{-residuo:.0f} dB"
    if credibile and residuo <= -25:
        testo = f"Lo strumentale combacia: dove la voce tace il resto scende di {meno}."
    elif credibile:
        testo = f"Lo strumentale combacia in parte: dove la voce tace restano tracce degli strumenti (scendono solo di {meno})."
    elif coerenza < 0.5:
        testo = "Le due tracce non combaciano: probabilmente non sono la stessa esecuzione. Il risultato non è una voce isolata."
    else:
        testo = ("Le due tracce si somigliano ma non si cancellano "
                 + (f"(gli strumenti scendono solo di {meno})" if residuo < 0 else "(gli strumenti non scendono affatto)")
                 + ": mix o master diversi, o un'altra esecuzione. Il risultato non è una voce isolata.")
    avanza(1.0)
    return {"credibile": bool(credibile), "fiducia": round(fiducia, 3), "scarto_s": round(a / FS, 6), "deriva_ppm": round(b * 1e6, 3),
            "guadagno_db": round(_db(abs(g)), 2), "residuo_db": round(residuo, 1), "testo": testo}


def _doppia(x: np.ndarray) -> np.ndarray:
    y = io_audio.vuoto((len(x), 2))
    y[:] = x
    return y


def _mediana_pesata(v: np.ndarray, peso: np.ndarray) -> float:
    ordine = np.argsort(v)
    somma = np.cumsum(peso[ordine])
    return float(v[ordine][np.searchsorted(somma, somma[-1] / 2)])
