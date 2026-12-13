"""Oberflaeche im Browser. Im Container: python gui.py, erreichbar auf Port 8377 (Anmeldung mit KL_PASSWORT)."""
import base64, difflib, hmac, io, json, os, queue, re, secrets, shutil, sys, threading, time, zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import kb

PORT = int(os.environ.get("KL_PORT", 8377))
BIND = os.environ.get("KL_BIND", "127.0.0.1")
PASSWORT = os.environ.get("KL_PASSWORT", "")
PARALLEL = max(1, int(os.environ.get("KL_PARALLEL") or 3))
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


def lauf(auswahl):
    offen = []
    for buch in auswahl:
        for b in sorted((kb.QUELLE / buch).glob("*.jpg")):
            if not all((kb.AUS / buch / f"{b.stem}_{k}.json").exists() for k in kb.teile(buch, b.name)):
                offen.append(b)
    status["gesamt"] = len(offen)
    pool = ThreadPoolExecutor(PARALLEL)
    try:
        status.update(schritt=1, text="Scan vorbereiten")
        auftraege = {pool.submit(kb.verarbeite, b): b for b in offen}
        for auftrag in as_completed(auftraege):
            b = auftraege[auftrag]
            ausgelassen = auftrag.result()  # eine Seite darf den Lauf nicht anhalten
            for n, grund in ausgelassen:
                log(f"{b.parent.name}: {n} uebersprungen ({grund})")
            if not ausgelassen:
                log(f"{b.parent.name}: {b.stem} fertig")
            kb.gesamt(b.parent.relative_to(kb.QUELLE).as_posix())  # Gesamtdateien laufen mit
            status["fertig"] += 1
    finally:
        pool.shutdown(wait=True, cancel_futures=True)  # angefangene Aufrufe zu Ende bringen, keine neuen
        kb.gesamt_alle(pdf_fuer=auswahl)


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


def speichere_korrektur(buch, name, text):
    text = text.replace("\r\n", "\n").strip()
    if not text or not (kb.AUS / buch / f"{name}.json").exists():
        raise ValueError("leerer Text oder Seite noch nicht verarbeitet")
    ziel = kb.korrektur(buch, name)
    if ziel.exists():  # fruehere Korrektur aufheben
        alt = kb.AUS / buch / "versionen" / name / f"{time.strftime('%Y%m%d-%H%M%S')}-korrektur.txt"
        alt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ziel, alt)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(text, encoding="utf-8")
    kb.korrigiere(buch, name)
    kb.gesamt(buch)


def lies(pfad):
    return json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else None


def seite(buch, name):
    alt, neu = lies(kb.AUS / buch / f"{name}.json"), lies(kb.AUS / buch / "neu" / f"{name}.json")
    teil = lambda d: d and {"text": kb.klartext(d), "kennzahlen": kb.kennzahlen(d), "warnungen": d["warnungen"],
                            "modelle": d.get("modelle", []),
                            "unsicher": [u for e in d["eintraege"] for u in e.get("unsicher") or [] if isinstance(u, str)]}
    diff = list(difflib.ndiff(kb.klartext(alt).split(), kb.klartext(neu).split())) if alt and neu else []
    return {"korrektur": alt and alt.get("korrigiert"), "alt": teil(alt), "neu": teil(neu), "diff": [t for t in diff if t[0] != "?"]}


def plan():
    return {"an": False, "zeit": "09:15", "gratis": True, "buecher": [], **kb.einst.get("taeglich", {})}


def plan_speichern(q):
    zeit = str(q.get("zeit", ""))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", zeit):
        raise ValueError("Uhrzeit als HH:MM angeben")
    auswahl = [b for b in q.get("buecher", []) if b in buecher()]
    if q.get("an") and not auswahl:
        raise ValueError("fuer den taeglichen Lauf zuerst Buecher ankreuzen")
    neu = {"an": bool(q.get("an")), "zeit": zeit, "gratis": bool(q.get("gratis")), "buecher": auswahl}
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
    auswahl = [b for b in p["buecher"] if b in buecher()]
    kb.einst["taeglich"] = {**p, "zuletzt": time.strftime("%Y-%m-%d")}
    kb.speichere_einst()
    if auswahl:
        kb.nur_gratis = p["gratis"]
        starte(lambda: lauf(auswahl))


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
        self.send_header("Cache-Control", "no-store")
        for name, wert in (kopf or {}).items():
            self.send_header(name, wert)
        if datei:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(datei))
        self.end_headers()
        self.wfile.write(inhalt)

    def erlaubt(self):
        """Mit Passwort: Basic-Anmeldung (Name beliebig). Ohne Passwort nur lokal, gegen DNS-Rebinding."""
        if not PASSWORT:
            if self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
                return True
            self.antwort({}, code=403)
            return False
        kopf = self.headers.get("Authorization", "")
        try:
            passwort = base64.b64decode(kopf.removeprefix("Basic ")).split(b":", 1)[1]
        except (ValueError, IndexError):
            passwort = b""
        if kopf.startswith("Basic ") and hmac.compare_digest(passwort, PASSWORT.encode()):
            return True
        if kopf:
            time.sleep(1)  # Durchprobieren bremsen
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Kurrentleser", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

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

    def ziel(self, q):
        buch, name = q.get("buch", ""), q.get("seite", "")
        if buch not in buecher() or name not in seitennamen(buch):
            raise ValueError("unbekannte Seite")
        return buch, name

    def do_GET(self):
        if self.path.startswith("/helfer/"):
            return self.helfer()
        if not self.erlaubt():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                self.antwort((kb.HIER / "gui.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/status":
                self.antwort({**status, "verbrauch": kb.verbrauch(), "gratis": kb.GRATIS, "limit": kb.GRATIS_LIMIT, "helfer": helfer_da()})
            elif u.path == "/plan":
                self.antwort({**plan(), "fest": kb.FEST})
            elif u.path == "/buecher":
                if not status["laeuft"]:  # waehrend eines Laufs nichts verschieben
                    kb.abgleichen()
                self.antwort({"quelle": str(kb.QUELLE), "ausgabe": str(kb.AUS), "hinweise": kb.HINWEISE,
                              "ereignisse": kb.EREIGNISSE, "buecher": list(uebersicht())})
            elif u.path == "/datei":
                if q.get("buch") not in buecher() or q.get("art") not in DOWNLOADS:
                    raise ValueError("unbekannte Datei")
                name, typ = DOWNLOADS[q["art"]]
                self.antwort((kb.AUS / q["buch"] / "_gesamt" / name).read_bytes(), typ,
                             datei=f"{Path(q['buch']).name} - {name}")
            elif u.path == "/helfer.zip":
                self.antwort(helfer_paket(q.get("adresse", "").rstrip("/")), "application/zip", datei="kurrentleser-helfer.zip")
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
        # Der eigene Header zwingt fremde Webseiten in eine Vorabfrage, die hier scheitert.
        if not self.erlaubt():
            return
        if self.headers.get("X-KB") != "1":
            return self.antwort({}, code=403)
        try:
            laenge = int(self.headers.get("Content-Length", 0))
            if not 0 <= laenge <= 2_000_000:
                raise ValueError("Anfrage zu gross")
            q = json.loads(self.rfile.read(laenge) or "{}")
            if self.path == "/stopp":
                stopp.set()
            elif self.path == "/start":
                if not status["laeuft"]:
                    kb.abgleichen()
                auswahl = [b for b in q["buecher"] if b in buecher()]
                if not auswahl:
                    raise ValueError("kein Buch ausgewaehlt")
                if status["laeuft"]:
                    raise ValueError("es laeuft schon ein Auftrag")
                kb.nur_gratis = bool(q.get("gratis"))
                starte(lambda: lauf(auswahl))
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
            elif self.path == "/korrektur":
                speichere_korrektur(*self.ziel(q), q["text"])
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
    if BIND != "127.0.0.1" and len(PASSWORT) < 12:
        sys.exit("KL_PASSWORT fehlt oder ist kuerzer als 12 Zeichen")
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    threading.Thread(target=planer, daemon=True).start()
    print(f"Oberflaeche auf {BIND}:{PORT}, {PARALLEL} Seiten gleichzeitig")
    return server


if __name__ == "__main__":
    start().serve_forever()
