"""Il pannello visto da internet: un cancello con nome e parola davanti a pannello.app (contenitore mixaggio_fuori, porta 10000 solo su 127.0.0.1, ci arriva il tunnel).
Senza sessione ogni indirizzo dà la stessa pagina di entrata, byte per byte. Nome e parola si mettono dal pannello di casa (pannello/accesso.py): finché mancano non entra nessuno, e da qui non si cambiano."""
import asyncio, base64, collections, hashlib, hmac, ipaddress, json, logging, os, re, secrets, time
from logging.handlers import RotatingFileHandler
from urllib.parse import parse_qs

from . import accesso

NOSTRE = {"", "api", "statici", "entra", "esci", "robots.txt", "favicon.ico"}
DURA, MINUTI, COLPI, FERMO, CORPO, PEZZO = 7 * 86400, 900, 10, 1800, 4_000_000, 34 * 2 ** 20      # sessione 7 giorni; 10 errori in 15 minuti = 30 minuti fuori
TETTI = {"dentro": 600, "fuori": 30, "entra": 10}                            # richieste al minuto per indirizzo (600: il Banco legge le tracce a pezzi)
BISCOTTO = "__Host-entrata"
DENTRO = "127.0.0.1:28484"                                                   # l'indirizzo che il pannello riconosce


STILE = ("body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0f0c;color:#dfeae2;color-scheme:dark;font:15px/24px 'Segoe UI Variable Text','Segoe UI',system-ui,sans-serif}form{width:min(20rem,86vw);display:grid;gap:16px}"
         "h1{font:500 24px/32px inherit;margin:0}label{display:grid;gap:4px;color:#9fb3a5}input,button{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid rgb(120 220 150/.22);background:#131a15;color:#dfeae2}"
         "button{background:#4ade80;border-color:#4ade80;color:#07120a;font-weight:500;cursor:pointer}:focus-visible{outline:2px solid #a7f3c0;outline-offset:2px}")
ENTRATA = ('<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Accesso</title>'
           f'<style>{STILE}</style></head><body><form method="post" action="/entra"><h1>Accesso</h1><label>Nome<input name="nome" autocomplete="username" required maxlength="60"></label>'
           '<label>Password<input name="parola" type="password" autocomplete="current-password" required maxlength="200"></label><button>Entra</button></form></body></html>').encode()
COMUNI = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Strict-Transport-Security": "max-age=31536000", "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
          "X-Robots-Tag": "noindex, nofollow", "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin"}
CSP = f"default-src 'none'; style-src 'sha256-{base64.b64encode(hashlib.sha256(STILE.encode()).digest()).decode()}'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
log = logging.getLogger("uvicorn.error")


def registro(dove):
    r = logging.getLogger("sicurezza.mixaggio"); r.setLevel(logging.INFO); r.propagate = False; r.handlers.clear()
    os.makedirs(os.path.dirname(dove), exist_ok=True)
    h = RotatingFileHandler(dove, maxBytes=2_000_000, backupCount=5, encoding="utf-8"); f = logging.Formatter("%(asctime)s.%(msecs)03dZ %(message)s", "%Y-%m-%dT%H:%M:%S"); f.converter = time.gmtime; h.setFormatter(f); r.addHandler(h)
    return r


class Cancello:
    def __init__(self, dentro, sito, dove_registro):
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]+", sito): raise SystemExit("manca il nome del sito: ACCESSO_SITO")
        self.dentro, self.sito, self.registro, self.versione = dentro, sito, registro(dove_registro), accesso.versione()
        self.sessioni, self.conti, self.errori, self.fermi, self.scritti = {}, collections.Counter(), {}, {}, {}
        self.minuto, self.fila = 0, asyncio.Semaphore(2)              # al massimo due controlli della parola insieme: ognuno usa 32 MB

    def scrivi(self, ip, tipo, via="", paese=""):
        ora = time.time()
        if ora - self.scritti.get((ip, tipo), 0) < 600: return        # un evento per indirizzo e tipo ogni 10 minuti
        if len(self.scritti) > 5000: self.scritti.clear()
        self.scritti[ip, tipo] = ora; self.registro.info("SICUREZZA %s", json.dumps({"tipo": tipo, "ip": ip, "paese": paese[:2] if paese.isalnum() else "", "path": re.sub(r"[^\x21-\x7e]", "?", via)[:200]}))

    def troppe(self, ip, quale):
        m = int(time.time() // 60)
        if m != self.minuto: self.minuto = m; self.conti.clear()
        self.conti[ip, quale] += 1
        return self.conti[ip, quale] > TETTI[quale]

    @staticmethod
    async def rispondi(send, codice, corpo=b"", tipo="text/plain; charset=utf-8", **altre):
        teste = {**COMUNI, "Content-Security-Policy": CSP, "Cache-Control": "no-store", "Content-Type": tipo, "Content-Length": str(len(corpo)), **{k.replace("_", "-"): v for k, v in altre.items()}}
        await send({"type": "http.response.start", "status": codice, "headers": [(k.lower().encode(), v.encode()) for k, v in teste.items()]})
        await send({"type": "http.response.body", "body": corpo})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan": return await self.dentro(scope, receive, send)
        if scope["type"] != "http": return
        teste = collections.defaultdict(list)
        for k, v in scope["headers"]: teste[k.decode("latin-1").lower()].append(v.decode("latin-1"))
        una = lambda k: teste[k][0] if len(teste[k]) == 1 else ""
        host, metodo, via = una("host"), scope["method"], scope["path"]
        if host == DENTRO and scope["client"] and scope["client"][0] == "127.0.0.1" and via == "/api/salute":
            return await self.dentro(scope, receive, send)            # il controllo di salute, da dentro il contenitore
        try:
            i = ipaddress.ip_address(una("cf-connecting-ip")); ip = str(ipaddress.ip_network((i, 64), False)) if i.version == 6 else str(i)
        except ValueError:
            return await self.rispondi(send, 403, b"No")               # non arriva dal tunnel
        if host != self.sito: return await self.rispondi(send, 403, b"No")
        ora, paese = time.time(), una("cf-ipcountry")
        if self.fermi.get(ip, 0) > ora: return await self.rispondi(send, 429, b"Riprova fra mezz'ora", Retry_After="1800")
        if (v := accesso.versione()) != self.versione: self.versione = v; self.sessioni.clear()      # parola cambiata: fuori tutti
        gettoni = re.findall(rf"(?:^|;\s*){BISCOTTO}=([\w-]{{43}})(?=;|$)", una("cookie"))
        chiave = hashlib.sha256(gettoni[0].encode()).digest() if len(gettoni) == 1 else b""
        entrato = self.sessioni.get(chiave, 0) > ora
        if not via.startswith("/statici/") or not entrato:
            if self.troppe(ip, "dentro" if entrato else "fuori"):
                self.scrivi(ip, "troppe", via, paese); return await self.rispondi(send, 429, b"Troppe richieste: riprova fra un minuto", Retry_After="60")
        nostra = una("origin") == f"https://{self.sito}"
        if via == "/entra" and metodo == "POST" and nostra: return await self.entra(ip, paese, receive, send)
        if not entrato and via.split("/")[1:2] and via.split("/")[1] not in NOSTRE: self.scrivi(ip, "sonda", via, paese)
        if not entrato: return await self.rispondi(send, 200, b"" if metodo == "HEAD" else ENTRATA, "text/html; charset=utf-8")
        if via in ("/esci", "/entra"):
            if via == "/esci" and not (metodo == "POST" and nostra): return await self.rispondi(send, 303, Location="/")      # un link di un altro sito non fa uscire
            if via == "/esci": self.sessioni.pop(chiave, None)
            return await self.rispondi(send, 303, Location="/", **({"Set_Cookie": f"{BISCOTTO}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Lax"} if via == "/esci" else {}))
        if via.startswith(("/api/accesso", "/api/ponte")) and metodo not in ("GET", "HEAD"): return await self.rispondi(send, 403, '{"errore":"questo si fa solo dal computer dello studio"}'.encode(), "application/json")
        if metodo not in ("GET", "HEAD") and not nostra:
            self.scrivi(ip, "origine_esterna", via, paese); return await self.rispondi(send, 403, b"Richiesta arrivata da un altro sito")
        # al pannello arriva come una pagina di questo PC: nome locale, niente intestazioni di chi chiama
        tolte = ("host", "origin", "cookie", "referer", "forwarded")
        puliti = [(k, v) for k, v in scope["headers"] if not (n := k.decode("latin-1").lower()).startswith(("cf-", "x-forwarded", "cdn-")) and n not in tolte] + [(b"host", DENTRO.encode())]
        letti, tetto = 0, PEZZO if via.endswith("/carica") else CORPO

        async def ricevi():
            nonlocal letti
            m = await receive(); letti += len(m.get("body", b""))
            return m if letti <= tetto else {"type": "http.disconnect"}

        async def manda(m):
            if m["type"] == "http.response.start":                    # mai nella memoria di Cloudflare: la vedrebbe anche chi non e' entrato
                fisse = {k.lower().encode(): v.encode() for k, v in COMUNI.items()} | {b"cache-control": b"private, no-cache" if via.startswith("/statici/") or via.endswith(("/audio", "/picchi")) else b"private, no-store"}
                m = {**m, "headers": [(k, v) for k, v in m["headers"] if k.lower() not in fisse] + list(fisse.items())}
            await send(m)
        await self.dentro({**scope, "headers": puliti, "scheme": "http", "server": ("127.0.0.1", 28484)}, ricevi, manda)

    async def entra(self, ip, paese, receive, send):
        if self.troppe(ip, "entra"):
            self.scrivi(ip, "troppe", "/entra", paese); return await self.rispondi(send, 429, b"Troppi tentativi: riprova fra un minuto", Retry_After="60")
        corpo = b""
        while True:
            m = await receive(); corpo += m.get("body", b"")
            if m["type"] == "http.disconnect" or len(corpo) > 2000: return await self.rispondi(send, 413, b"No")
            if not m.get("more_body"): break
        try: d = parse_qs(corpo.decode(), max_num_fields=5)
        except ValueError: d = {}
        nome, parola = (d.get(k, [""])[0] for k in ("nome", "parola"))
        chi, sale, atteso = accesso.leggi() or ("", bytes(16), b"")
        async with self.fila: fatta = await asyncio.to_thread(accesso.impronta, parola[:200], sale)
        bene = hmac.compare_digest(fatta, atteso) & hmac.compare_digest(nome.encode(), chi.encode()); ora = time.time()
        if not bene:
            colpi = self.errori[ip] = [t for t in self.errori.get(ip, []) if ora - t < MINUTI] + [ora]; self.scrivi(ip, "login_fallito", "/entra", paese)
            if len(colpi) >= COLPI:
                self.fermi[ip] = ora + FERMO; self.errori.pop(ip); self.scrivi(ip, "blocco", "/entra", paese); log.warning("accesso: un indirizzo bloccato per 30 minuti")
            for d_ in (self.errori, self.fermi):
                if len(d_) > 5000: d_.pop(next(iter(d_)))
            return await self.rispondi(send, 200, ENTRATA, "text/html; charset=utf-8")
        gettone = secrets.token_urlsafe(32); self.errori.pop(ip, None)
        self.sessioni = dict(sorted(((k, v) for k, v in self.sessioni.items() if v > ora), key=lambda q: q[1])[-19:])      # al massimo 20 dispositivi
        self.sessioni[hashlib.sha256(gettone.encode()).digest()] = ora + DURA; log.info("accesso riuscito")
        await self.rispondi(send, 303, Location="/", Set_Cookie=f"{BISCOTTO}={gettone}; Path=/; Max-Age={DURA}; Secure; HttpOnly; SameSite=Lax")



from .app import app as pannello  # noqa: E402

accesso.DA_INTERNET = True                                 # seconda chiusura, dentro la rotta stessa

app = Cancello(pannello, os.environ.get("ACCESSO_SITO", ""), os.environ.get("SICUREZZA_LOG", "/dati/sicurezza/fuori.log"))
