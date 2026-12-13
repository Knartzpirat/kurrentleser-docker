"""Oberflaeche im Browser. Im Container: python gui.py, erreichbar auf Port 8377 (Anmeldung mit eigenen Konten)."""
import difflib, hmac, io, json, os, queue, re, secrets, shutil, sys, threading, time, zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import ablage
import hochladen
import kb
import konten
import mcp

PORT = int(os.environ.get("KL_PORT", 8377))
BIND = os.environ.get("KL_BIND", "127.0.0.1")
PARALLEL = max(1, int(os.environ.get("KL_PARALLEL") or 3))
# Laeufe, Schluessel, Kosten und Konten verwaltet nur der Admin
MITGLIED_DARF = {"/korrektur", "/tags", "/passwort", "/abmelden"}
NUR_ADMIN_LESEN = {"/helfer.zip", "/mitglieder"}
DOWNLOADS = {"pdf": ("buch.pdf", "application/pdf"), "text": ("buch.md", "text/markdown; charset=utf-8"),
             "personen": ("personen.csv", "text/csv; charset=utf-8")}

status = {"laeuft": False, "schritt": 0, "text": "Bereit", "buch": "", "seite": "", "fertig": 0, "gesamt": 0, "log": []}
vorschau = b""
stopp = threading.Event()
schloss = threading.Lock()


class Abbruch(Exception):
    pass


# PC-Helfer: der PC holt sich Auftraege ab. So braucht der Server weder seine Adresse noch eine Firewall-Freigabe.
warteschlange, offen = queue.Queue(), {}
helfer_zuletzt = 0.0
HELFER_FRIST = 30  # ohne Lebenszeichen gilt der PC als aus


def helfer_da():
    return time.time() - helfer_zuletzt < HELFER_FRIST


def helfer_lies(bild, welches):
    auftrag = {"bild": bild, "welches": welches, "fertig": threading.Event(), "ergebnis": {}}
    nr = secrets.token_hex(8)
    offen[nr] = auftrag
    warteschlange.put(nr)
    try:
        ende = time.time() + 900
        while not auftrag["fertig"].wait(2):
            if not helfer_da() or time.time() > ende:
                raise ValueError("PC-Helfer antwortet nicht mehr")
        e = auftrag["ergebnis"]
        if "fehler" in e:
            raise ValueError("PC-Helfer: " + str(e["fehler"])[:200])
        return [str(z) for z in e["zeilen"]], int(e.get("vram", 0))
    finally:
        offen.pop(nr, None)


def helfer_token():
    f = kb.DATEN / "helfer_token"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(24), encoding="ascii")
        f.chmod(0o600)
    return f.read_text(encoding="ascii").strip()


def helfer_paket(adresse):
    """ZIP fuer den PC: Programm, Installer und die fertige Verbindung zu diesem Server."""
    if not re.fullmatch(r"https?://[A-Za-z0-9.\-_]+(:\d{1,5})?", adresse):
        raise ValueError("Adresse bitte als http://name:8377 angeben")
    ordner = kb.HIER / "helfer" if (kb.HIER / "helfer").is_dir() else kb.HIER.parent / "pc-helfer"
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ordner.iterdir()):
            if f.suffix not in (".py", ".txt", ".bat", ".ps1") or not f.is_file():
                continue
            inhalt = f.read_bytes()
            if f.suffix in (".bat", ".ps1"):
                inhalt = inhalt.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            z.writestr(f.name, inhalt)
        z.writestr("verbindung.json", json.dumps({"server": adresse, "token": helfer_token()}))
    return puffer.getvalue()


def melde(schritt, text, buch, seite, bild):
    global vorschau
    if stopp.is_set():
        raise Abbruch
    vorschau = bild
    status.update(schritt=schritt, text=text, buch=buch, seite=seite)


def log(text):
    status["log"] = (status["log"] + [time.strftime("%H:%M ") + text])[-30:]


kb.melde = melde
kb.gpu_da, kb.gpu_lies = helfer_da, helfer_lies


def buecher():
    return kb.BUECHER


seitennamen = kb.seitennamen


def uebersicht():
    for buch in buecher():
        alle = seitennamen(buch)
        da = sum((kb.AUS / buch / f"{n}.json").exists() for n in alle)
        yield {"name": buch, "fertig": da, "gesamt": len(alle), "profil": kb.INFO[buch]["profil"],
               "fehler": len(kb.fehlerliste(buch))}


def starte(arbeit):
    """Nur ein Auftrag gleichzeitig."""
    with schloss:
        if status["laeuft"]:
            return False
        status.update(laeuft=True, fertig=0, gesamt=0, schritt=0, text="Startet", log=[])
    stopp.clear()
    kb._leer.clear()

    def rahmen():
        try:
            arbeit()
            status["text"] = "Fertig"
        except Abbruch:
            status["text"] = "Angehalten"
        except (SystemExit, Exception) as e:  # kb bricht mit sys.exit und Klartext ab
            status["text"] = f"Gestoppt: {e}"
        log(status["text"])
        status["laeuft"] = False

    threading.Thread(target=rahmen, daemon=True).start()
    return True


def reihe():
    """Was als Naechstes gelesen wird, in dieser Reihenfolge. Frueher stand die Auswahl im Tagesplan."""
    gespeichert = kb.einst.get("reihe", kb.einst.get("taeglich", {}).get("buecher", []))
    return [b for b in gespeichert if b in buecher()]


def reihe_setzen(namen):
    if not isinstance(namen, list):
        raise ValueError("unbekannte Anfrage")
    kb.einst["reihe"] = [b for b in dict.fromkeys(str(n) for n in namen) if b in buecher()]
    kb.speichere_einst()


def offene(buch):
    return [b for b in sorted((kb.QUELLE / buch).glob("*.jpg"))
            if not all((kb.AUS / buch / f"{b.stem}_{k}.json").exists() for k in kb.teile(buch, b.name))]


def lauf(auswahl):
    """auswahl: feste Liste oder Funktion. Eine Funktion wird vor jeder Seite neu gefragt, so wirkt ein Umsortieren sofort."""
    liste = auswahl if callable(auswahl) else lambda: auswahl
    versucht, laufend, beruehrt = set(), {}, set()
    pool = ThreadPoolExecutor(PARALLEL)
    try:
        status.update(schritt=1, text="Scan vorbereiten")
        while True:
            rest = [(buch, b) for buch in liste() for b in offene(buch) if b not in versucht]
            status["gesamt"] = status["fertig"] + len(laufend) + len(rest)
            for buch, b in rest[:PARALLEL - len(laufend)]:
                versucht.add(b)
                beruehrt.add(buch)
                laufend[pool.submit(kb.verarbeite, b)] = b
            if not laufend:
                break
            for auftrag in wait(laufend, return_when=FIRST_COMPLETED).done:
                b = laufend.pop(auftrag)
                ausgelassen = auftrag.result()  # eine Seite darf den Lauf nicht anhalten
                for n, grund in ausgelassen:
                    log(f"{b.parent.name}: {n} uebersprungen ({grund})")
                if not ausgelassen:
                    log(f"{b.parent.name}: {b.stem} fertig")
                kb.gesamt(b.parent.relative_to(kb.QUELLE).as_posix())  # Gesamtdateien laufen mit
                status["fertig"] += 1
    finally:
        pool.shutdown(wait=True, cancel_futures=True)  # angefangene Aufrufe zu Ende bringen, keine neuen
        kb.gesamt_alle(pdf_fuer=sorted(beruehrt | set(liste())))


def neu_scannen(buch, name):
    neu = kb.AUS / buch / "neu"
    ablegen(buch, name, neu, "verworfen")
    stamm, kurz = name.rsplit("_", 1)
    status["gesamt"] = 1
    status.update(schritt=1, text="Scan vorbereiten", buch=buch, seite=name)
    for n, grund in kb.verarbeite(kb.QUELLE / buch / f"{stamm}.jpg", ordner=neu, nur=kurz):
        raise RuntimeError(f"{n} nicht lesbar: {grund}")
    status["fertig"] = 1


def dateien(ordner, name):
    return [*ordner.glob(f"{name}.*"), *ordner.glob(f"roh/{name}.*")]


def ablegen(buch, name, ordner, grund):
    """Nichts loeschen: alte Fassungen wandern nach versionen/<seite>/<zeit>-<grund>/."""
    alte = dateien(ordner, name)
    if alte:
        ziel = kb.AUS / buch / "versionen" / name / f"{time.strftime('%Y%m%d-%H%M%S')}-{grund}"
        for f in alte:
            z = ziel / f.relative_to(ordner)
            z.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(f, z)


def entscheide(buch, name, nehmen):
    ordner, neu = kb.AUS / buch, kb.AUS / buch / "neu"
    if not (neu / f"{name}.json").exists():
        return
    if not nehmen:
        return ablegen(buch, name, neu, "verworfen")
    ablegen(buch, name, ordner, "ersetzt")
    for f in dateien(neu, name):
        z = ordner / f.relative_to(neu)
        z.parent.mkdir(exist_ok=True)
        shutil.move(f, z)
    kb.korrigiere(buch, name)  # eine vorhandene Korrektur bleibt gueltig
    kb.gesamt(buch)


def speichere_korrektur(buch, name, text, wer):
    text = text.replace("\r\n", "\n").strip()
    if not text or not (kb.AUS / buch / f"{name}.json").exists():
        raise ValueError("leerer Text oder Seite noch nicht verarbeitet")
    ziel = kb.korrektur(buch, name)
    if ziel.exists():  # fruehere Korrektur aufheben
        alt = kb.AUS / buch / "versionen" / name / f"{time.strftime('%Y%m%d-%H%M%S')}-korrektur.txt"
        alt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ziel, alt)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    verlauf = korrektur_verlauf(buch, name)
    verlauf.append({"wer": wer, "wann": time.strftime("%d.%m.%Y %H:%M"), "text": text})
    ziel.write_text(text, encoding="utf-8")
    ziel.with_suffix(".json").write_text(json.dumps(verlauf, ensure_ascii=False), encoding="utf-8")
    kb.korrigiere(buch, name)
    kb.gesamt(buch)


def lies(pfad):
    return json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else None


def korrektur_verlauf(buch, name):
    ziel = kb.korrektur(buch, name)
    verlauf = lies(ziel.with_suffix(".json")) or []
    if not verlauf and ziel.exists():  # Korrektur aus der Zeit vor den Konten
        verlauf = [{"wer": "unbekannt", "wann": "", "text": ziel.read_text(encoding="utf-8")}]
    return verlauf


def autoren(maschine, verlauf):
    """Je Wort der letzten Fassung: wer es von Hand geschrieben hat, None = so von der KI gelesen."""
    woerter, von = maschine.split(), [None] * len(maschine.split())
    for stand in verlauf:
        neu = stand["text"].split()
        neu_von = [stand["wer"]] * len(neu)
        for art, i1, i2, j1, j2 in difflib.SequenceMatcher(None, woerter, neu, autojunk=False).get_opcodes():
            if art == "equal":
                neu_von[j1:j2] = von[i1:i2]
        woerter, von = neu, neu_von
    return von


def seite(buch, name):
    alt, neu = lies(kb.AUS / buch / f"{name}.json"), lies(kb.AUS / buch / "neu" / f"{name}.json")
    teil = lambda d: d and {"text": kb.klartext(d), "kennzahlen": kb.kennzahlen(d), "warnungen": d["warnungen"],
                            "modelle": d.get("modelle", []),
                            "unsicher": [u for e in d["eintraege"] for u in e.get("unsicher") or [] if isinstance(u, str)]}
    diff = list(difflib.ndiff(kb.klartext(alt).split(), kb.klartext(neu).split())) if alt and neu else []
    verlauf = korrektur_verlauf(buch, name) if alt and alt.get("korrigiert") else []
    return {"autoren": autoren(kb.klartext(alt), verlauf) if verlauf else [],
            "stand": [{"wer": s["wer"], "wann": s["wann"]} for s in verlauf[-1:]],
            "korrektur": alt and alt.get("korrigiert"), "alt": teil(alt), "neu": teil(neu), "diff": [t for t in diff if t[0] != "?"]}


def plan():
    return {"an": False, "zeit": "09:15", "gratis": True, **kb.einst.get("taeglich", {}), "buecher": reihe()}


def plan_speichern(q):
    zeit = str(q.get("zeit", ""))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", zeit):
        raise ValueError("Uhrzeit als HH:MM angeben")
    if "buecher" in q:
        reihe_setzen(q["buecher"])
    else:
        kb.einst.setdefault("reihe", kb.einst.get("taeglich", {}).get("buecher", []))
    if q.get("an") and not reihe():
        raise ValueError("fuer den taeglichen Lauf zuerst Buecher in die Warteschlange stellen")
    neu = {"an": bool(q.get("an")), "zeit": zeit, "gratis": bool(q.get("gratis"))}
    # liegt die Uhrzeit heute schon hinter uns, beginnt der Plan erst morgen
    neu["zuletzt"] = time.strftime("%Y-%m-%d") if time.strftime("%H:%M") >= zeit else ""
    kb.einst["taeglich"] = neu
    kb.speichere_einst()


def faellig(p, jetzt):
    return p["an"] and time.strftime("%H:%M", jetzt) >= p["zeit"] and p.get("zuletzt") != time.strftime("%Y-%m-%d", jetzt)


def planer_schritt():
    p = plan()
    if not faellig(p, time.localtime()) or status["laeuft"]:
        return
    kb.abgleichen()
    kb.einst.setdefault("reihe", p["buecher"])  # alte Auswahl uebernehmen, bevor sie aus dem Plan faellt
    kb.einst["taeglich"] = {**p, "zuletzt": time.strftime("%Y-%m-%d")}
    kb.speichere_einst()
    if reihe():
        kb.nur_gratis = p["gratis"]
        starte(lambda: lauf(reihe))


def planer():
    while True:
        try:
            planer_schritt()
        except Exception as e:  # der Planer darf nie sterben
            print("Planer:", e)
        time.sleep(30)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, inhalt, typ="application/json", code=200, datei=None, kopf=None):
        if typ == "application/json":
            inhalt = json.dumps(inhalt, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(inhalt)))
        kopf = {"Cache-Control": "no-store", **(kopf or {})}
        for name, wert in kopf.items():
            self.send_header(name, wert)
        if datei:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(datei))
        self.end_headers()
        self.wfile.write(inhalt)

    def sitzung(self):
        try:
            return SimpleCookie(self.headers.get("Cookie", "")).get("kl").value
        except (CookieError, AttributeError):
            return ""

    def cookie(self, sid, dauer=konten.SITZUNG_TAGE * 86400):
        sicher = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return {"Set-Cookie": f"kl={sid}; Path=/; Max-Age={dauer}; HttpOnly; SameSite=Lax{sicher}"}

    def anfrage(self):
        laenge = int(self.headers.get("Content-Length", 0))
        if not 0 <= laenge <= 2_000_000:
            raise ValueError("Anfrage zu gross")
        q = json.loads(self.rfile.read(laenge) or "{}")
        if not isinstance(q, dict):
            raise ValueError("unbekannte Anfrage")
        return q

    def ohne_anmeldung(self, q):
        """Einrichten, Anmelden, Einladung annehmen. Antwortet mit dem Sitzungs-Cookie."""
        if self.path == "/anmelden":
            sid = konten.anmelden(q.get("name", ""), q.get("passwort", ""))
        elif self.path == "/einrichten":
            sid = konten.einrichten(q.get("code", ""), q.get("name", ""), q.get("passwort", ""))
        elif self.path == "/annehmen":
            sid = konten.annehmen(q.get("token", ""), q.get("passwort", ""))
        elif self.path == "/einladung":
            return self.antwort({"name": konten.einladung(q.get("token", ""))["name"]})
        else:
            return self.antwort({}, code=401)
        self.antwort({"ok": True}, kopf=self.cookie(sid))

    def mcp(self):
        """Zugang fuer KI-Assistenten: eigener Schluessel statt Anmeldung, nur lesend."""
        herkunft = self.headers.get("Origin")
        if herkunft and urlparse(herkunft).netloc != self.headers.get("Host"):
            return self.antwort({}, code=403)  # fremde Webseite im Browser
        if not mcp.erlaubt(self.headers.get("Authorization")):
            time.sleep(1)
            return self.antwort({}, code=401)
        schema = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
        try:
            a = mcp.antworte(self.anfrage(), f"{schema}://{self.headers.get('Host', '')}")
        except ValueError as e:
            return self.antwort({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}, code=400)
        if a is None:
            return self.antwort(b"", "text/plain", code=202)
        self.antwort(a)

    def helfer(self):
        """Anfragen des PC-Helfers, angemeldet mit seinem eigenen Token statt mit dem Passwort."""
        global helfer_zuletzt
        if not hmac.compare_digest(self.headers.get("X-Token", "").encode(), helfer_token().encode()):
            time.sleep(1)
            return self.antwort({}, code=403)
        helfer_zuletzt = time.time()
        u = urlparse(self.path)
        if self.command == "GET" and u.path == "/helfer/ping":
            return self.antwort({})
        if self.command == "GET" and u.path == "/helfer/auftrag":
            try:
                nr = warteschlange.get(timeout=20)
                while nr not in offen:  # inzwischen aufgegeben
                    nr = warteschlange.get_nowait()
            except queue.Empty:
                return self.antwort(b"", "image/jpeg", code=204)
            a = offen.get(nr)
            if not a:
                return self.antwort(b"", "image/jpeg", code=204)
            return self.antwort(a["bild"], "image/jpeg", kopf={"X-Auftrag": nr, "X-Welches": a["welches"]})
        if self.command == "POST" and u.path == "/helfer/ergebnis":
            laenge = int(self.headers.get("Content-Length", 0))
            a = offen.get(parse_qs(u.query).get("nr", [""])[0])
            if not 0 < laenge <= 2_000_000:
                return self.antwort({}, code=400)
            e = json.loads(self.rfile.read(laenge))
            if a and isinstance(e, dict) and ("fehler" in e or isinstance(e.get("zeilen"), list)):
                a["ergebnis"] = e
                a["fertig"].set()
            return self.antwort({})
        return self.antwort({}, code=404)

    def hochladen(self, ich):
        """Ein Teilstueck einer Datei; beim letzten wird sie einsortiert bzw. entpackt."""
        laenge = int(self.headers.get("Content-Length", 0))
        if not 0 <= laenge <= hochladen.MAX_STUECK:
            raise ValueError("Teilstueck zu gross")
        daten = self.rfile.read(laenge)  # auch bei Ablehnung lesen, sonst sieht der Browser nur einen Abbruch
        if not ich:
            return self.antwort({}, code=401)
        if not ich["hochladen"]:
            return self.antwort({"fehler": "du darfst nichts hochladen"}, code=403)
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query, keep_blank_values=True).items()}
        teil = hochladen.stueck(kb.QUELLE, q["id"], int(q["offset"]), daten)
        if q.get("ende") != "1":
            return self.antwort({"ok": True})
        # shortcut: entpackt in dieser Anfrage; dauert das ueber 100 s, meldet Cloudflare einen Fehler, obwohl es weiterlaeuft
        self.antwort({"ok": True, **hochladen.fertig(kb.QUELLE, teil, q["pfad"], q.get("ziel", ""))})

    def ziel(self, q):
        buch, name = q.get("buch", ""), q.get("seite", "")
        if buch not in buecher() or name not in seitennamen(buch):
            raise ValueError("unbekannte Seite")
        return buch, name

    def do_GET(self):
        if self.path.startswith("/helfer/"):
            return self.helfer()
        if self.path == "/mcp":  # kein dauerhafter Datenstrom
            return self.antwort({}, code=405)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":  # ohne Daten; die Seite zeigt Anmeldung oder Oberflaeche
            return self.antwort((kb.HIER / "gui.html").read_bytes(), "text/html; charset=utf-8",
                                kopf={"X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        if u.path == "/logo.png":
            return self.antwort((kb.HIER / "logo.png").read_bytes(), "image/png")
        ich = konten.wer(self.sitzung())
        if u.path == "/ich":
            return self.antwort(ich or {"einrichtung": bool(konten.einrichtungscode)}, code=200 if ich else 401)
        if not ich:
            return self.antwort({}, code=401)
        if u.path in NUR_ADMIN_LESEN and ich["rolle"] != "admin":
            return self.antwort({"fehler": "nur der Admin"}, code=403)
        try:
            if u.path == "/mitglieder":
                self.antwort(konten.liste())
            elif u.path == "/status":
                self.antwort({**status, "verbrauch": kb.verbrauch(), "gratis": kb.GRATIS, "limit": kb.GRATIS_LIMIT, "helfer": helfer_da()})
            elif u.path == "/plan":
                self.antwort({**plan(), "fest": kb.FEST, "mcp": mcp.aktiv()})
            elif u.path == "/buecher":
                if not status["laeuft"]:  # waehrend eines Laufs nichts verschieben
                    kb.abgleichen()
                self.antwort({"quelle": str(kb.QUELLE), "ausgabe": str(kb.AUS), "hinweise": kb.HINWEISE,
                              "ereignisse": kb.EREIGNISSE, "buecher": list(uebersicht()), "reihe": reihe()})
            elif u.path == "/datei":
                if q.get("buch") not in buecher() or q.get("art") not in DOWNLOADS:
                    raise ValueError("unbekannte Datei")
                name, typ = DOWNLOADS[q["art"]]
                self.antwort((kb.AUS / q["buch"] / "_gesamt" / name).read_bytes(), typ,
                             datei=f"{Path(q['buch']).name} - {name}")
            elif u.path == "/helfer.zip":
                self.antwort(helfer_paket(q.get("adresse", "").rstrip("/")), "application/zip", datei="kurrentrixx-helfer.zip")
            elif u.path == "/vorschau":
                self.antwort(vorschau, "image/jpeg")
            elif u.path == "/seiten":
                if q.get("buch") not in buecher():
                    raise ValueError("unbekanntes Buch")
                liste = []
                for f in sorted((kb.AUS / q["buch"]).glob("*.json")):
                    d = lies(f)
                    liste.append({"name": f.stem, "gleich": d.get("uebereinstimmung"), "warnungen": len(d["warnungen"]),
                                  "neu": (f.parent / "neu" / f.name).exists(), "korrigiert": "korrigiert" in d})
                for f in sorted((kb.AUS / q["buch"] / "fehler").glob("*.txt")):
                    if not (f.parent.parent / f"{f.stem}.json").exists():
                        liste.append({"name": f.stem, "fehler": f.read_text(encoding="utf-8")})
                self.antwort(liste)
            elif u.path == "/index":
                self.antwort(list(ablage.index(buecher(), q.get("q", "")[:200])))
            elif u.path == "/tags":
                self.antwort(ablage.tags(self.ziel(q)[0]).get(q["seite"], []))
            elif u.path == "/mini":
                self.antwort(ablage.mini(*self.ziel(q)), "image/jpeg", kopf={"Cache-Control": "private, max-age=86400"})
            elif u.path == "/messung":
                self.antwort(kb.messwerte())
            elif u.path == "/seite":
                self.antwort(seite(*self.ziel(q)))
            elif u.path in ("/scan", "/pdf"):
                buch, name = self.ziel(q)
                if u.path == "/pdf":
                    self.antwort((kb.AUS / buch / f"{name}.pdf").read_bytes(), "application/pdf")
                else:
                    stamm, kurz = name.rsplit("_", 1)
                    bild = next(b for k, _, b in kb.haelften(kb.QUELLE / buch / f"{stamm}.jpg", kb.teile(buch, f"{stamm}.jpg")) if k == kurz)
                    self.antwort(bild, "image/jpeg")
            else:
                self.antwort({}, code=404)
        except (ValueError, OSError) as e:
            self.antwort({"fehler": str(e)}, code=400)

    def do_POST(self):
        if self.path.startswith("/helfer/"):
            return self.helfer()
        if self.path == "/mcp":
            return self.mcp()
        # Der eigene Header zwingt fremde Webseiten in eine Vorabfrage, die hier scheitert.
        if self.headers.get("X-KB") != "1":
            return self.antwort({}, code=403)
        try:
            ich = konten.wer(self.sitzung())
            if urlparse(self.path).path == "/hochladen":
                return self.hochladen(ich)
            q = self.anfrage()
            if not ich:
                return self.ohne_anmeldung(q)
            if self.path not in MITGLIED_DARF and ich["rolle"] != "admin":
                return self.antwort({"fehler": "nur der Admin"}, code=403)
            if self.path == "/abmelden":
                konten.abmelden(self.sitzung())
                return self.antwort({"ok": True}, kopf=self.cookie("", 0))
            elif self.path == "/passwort":
                sid = konten.passwort_aendern(ich["name"], q.get("alt", ""), q.get("neu", ""))
                return self.antwort({"ok": True}, kopf=self.cookie(sid))
            elif self.path == "/einladen":
                return self.antwort(konten.einladen(q.get("name", ""), q.get("email", ""), q.get("rolle", ""), str(q.get("adresse", "")), bool(q.get("hochladen"))))
            elif self.path == "/rechte":
                konten.recht_hochladen(str(q.get("name", "")), q.get("hochladen"))
            elif self.path == "/entfernen":
                konten.entfernen(str(q.get("name", "")), ich["name"])
            elif self.path == "/mcp-schluessel":
                if q.get("an"):
                    return self.antwort({"ok": True, "schluessel": mcp.schluessel_neu()})
                mcp.schluessel_weg()
            elif self.path == "/postausgang":
                konten.smtp_speichern(q)
            elif self.path == "/stopp":
                stopp.set()
            elif self.path == "/start":
                if not status["laeuft"]:
                    kb.abgleichen()
                auswahl = [b for b in q["buecher"] if b in buecher()] if "buecher" in q else reihe
                if not (auswahl() if callable(auswahl) else auswahl):
                    raise ValueError("kein Buch ausgewaehlt")
                if status["laeuft"]:
                    raise ValueError("es laeuft schon ein Auftrag")
                kb.nur_gratis = bool(q.get("gratis"))
                starte(lambda: lauf(auswahl))
            elif self.path == "/reihe":  # auch waehrend eines Laufs
                reihe_setzen(q["buecher"])
            elif self.path == "/neu":
                buch, name = self.ziel(q)
                if status["laeuft"]:
                    raise ValueError("es laeuft schon ein Auftrag")
                kb.nur_gratis = bool(q.get("gratis"))
                starte(lambda: neu_scannen(buch, name))
            elif self.path == "/gesamt":
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                starte(lambda: (status.update(text="Gesamtdateien werden erstellt"), kb.gesamt_alle()))
            elif self.path == "/profil":
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                kb.profil_setzen([b for b in q["buecher"] if b in buecher()], q["profil"])
            elif self.path == "/entscheiden":
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                entscheide(*self.ziel(q), bool(q.get("nehmen")))
            elif self.path == "/tags":
                return self.antwort({"tags": ablage.tags_setzen(*self.ziel(q), q["tags"])})
            elif self.path == "/tagvorschlag":
                buch, name = self.ziel(q)
                vorhandene = sorted({t for b in buecher() for l in ablage.tags(b).values() for t in l})
                return self.antwort({"tags": ablage.vorschlag(buch, name, vorhandene, q.get("gratis") is not False)})
            elif self.path == "/korrektur":
                speichere_korrektur(*self.ziel(q), q["text"], ich["name"])
            elif self.path == "/quelle":
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                kb.ordner_aendern(q["quelle"].strip(), q.get("ausgabe", "").strip())
            elif self.path == "/plan":
                plan_speichern(q)
            else:
                return self.antwort({}, code=404)
            self.antwort({"ok": True})
        except (ValueError, KeyError, TypeError, OSError) as e:
            self.antwort({"fehler": str(e)}, code=400)


def start():
    konten.lade(kb.DATEN)
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    threading.Thread(target=planer, daemon=True).start()
    print(f"Oberflaeche auf {BIND}:{PORT}, {PARALLEL} Seiten gleichzeitig")
    if konten.einrichtungscode:
        print(f"Noch kein Konto. Einrichtungscode fuer den Admin: {konten.einrichtungscode}", flush=True)
    return server


if __name__ == "__main__":
    start().serve_forever()
