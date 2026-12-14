"""Oberflaeche im Browser. Im Container: python gui.py, erreichbar auf Port 8377 (Anmeldung mit eigenen Konten)."""
import difflib, io, json, os, re, shutil, sys, threading, time, traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from PIL import Image

import ablage
import auswertung
import hochladen
import kb
import konten
import mcp

PORT = int(os.environ.get("KL_PORT", 8377))
BIND = os.environ.get("KL_BIND", "127.0.0.1")
PARALLEL = max(1, int(os.environ.get("KL_PARALLEL") or 3))
# Laeufe, Schluessel, Kosten und Konten verwaltet nur der Admin
MITGLIED_DARF = {"/korrektur", "/tags", "/passwort", "/abmelden"}
NUR_ADMIN_LESEN = {"/auswertung", "/ki", "/vergleich", "/seitenwahl", "/tests", "/mitglieder", "/dienste", "/modelle"}
DOWNLOADS = {"pdf": ("buch.pdf", "application/pdf"), "text": ("buch.md", "text/markdown; charset=utf-8"),
             "personen": ("personen.csv", "text/csv; charset=utf-8")}

status = {"laeuft": False, "schritt": 0, "text": "Bereit", "buch": "", "seite": "", "durchgang": "", "fertig": 0, "gesamt": 0, "letzte": None, "log": []}
vorschau = b""
stopp = threading.Event()
schloss = threading.Lock()


class Abbruch(Exception):
    pass


def melde(schritt, text, buch, seite, bild):
    global vorschau
    if stopp.is_set():
        raise Abbruch
    vorschau = bild
    status.update(schritt=schritt, text=text, buch=buch, seite=seite, token=None)


def log(text):
    status["log"] = (status["log"] + [time.strftime("%H:%M ") + text])[-30:]


kb.melde = melde
kb.fertig = lambda buch, seite: status.update(letzte={"buch": buch, "seite": seite})


def warte(sekunden, grund=""):
    status["pause"] = grund
    try:
        if not status["laeuft"]:
            time.sleep(sekunden)
        elif stopp.wait(sekunden):
            raise Abbruch
    finally:
        status["pause"] = ""


kb.warte = warte
kb.zaehle = lambda n, sek: status.update(token=n, tempo=round(n / sek, 1) if sek > 1 else 0)


def buecher():
    return kb.BUECHER


seitennamen = kb.seitennamen


def uebersicht():
    for buch in buecher():
        alle = seitennamen(buch)
        da = sum((kb.AUS / buch / f"{n}.json").exists() for n in alle)
        yield {"name": buch, "fertig": da, "gesamt": len(alle), "profil": kb.INFO[buch]["profil"],
               "fehler": len(kb.fehlerliste(buch))}


def ergebnis_kurz(buch):
    e = {k: v for k, v in kb.einst.get("zweitleser", {}).get(buch, {}).items() if k not in ("soll", "kandidaten")}
    if "ergebnisse" in e:
        e["ergebnisse"] = [{k: v for k, v in x.items() if k != "texte"} for x in e["ergebnisse"]]
    return {"buch": buch, **e}


def ki_stand():
    """Alles fuer den KI-Bereich: Dienste mit Modellen (und warum nicht), Pruefung des 2. Lesers, Testergebnisse, Messwerte."""
    namen = {d: n for d, (n, _) in kb.alle_dienste().items()}

    def frage(d):
        try:
            return {"id": d, "name": namen[d], "url": kb.adresse(d), "lokal": kb.lokal(d + ":"), "fehler": "", "modelle": kb.modell_info(d)}
        except ValueError as e:
            return {"id": d, "name": namen[d], "url": kb.adresse(d), "lokal": kb.lokal(d + ":"), "fehler": str(e), "modelle": []}

    with ThreadPoolExecutor(8) as pool:  # ein stummer Dienst haelt die anderen nicht auf
        dienste = list(pool.map(frage, kb.eingerichtet()))
    tempo = {m: round(z["sek"] / z["n"]) for m, z in kb.verbrauch().items() if z.get("n") and z.get("sek")}
    return {"dienste": dienste, "favoriten": kb.einst.get("favoriten", []), "rollen": kb.einst.get("rollen", {}), "pruefung": kb.pruefung(), "leser1": kb.wahl("leser1", kb.LESER[0]), "schieds": kb.wahl("schiedsrichter", kb.SCHIEDSRICHTER), "teilnehmer": eigene if (eigene := kb.pruefung()["modelle"]) is not None else kb.moegliche_leser(bekannt={d["id"]: d["modelle"] for d in dienste}),
            "buecher": [ergebnis_kurz(b) for b in buecher()],
            "tests": kb.einst.get("tests", {}), "messung": kb.messwerte(), "tempo": tempo}


def merke_lauf(**felder):
    """Wie der letzte Leselauf steht; bleibt ueber einen Neustart erhalten. grund "" = laeuft."""
    kb.einst["letzter_lauf"] = {**kb.einst.get("letzter_lauf", {}), **felder, "zeit": int(time.time())}
    kb.speichere_einst()


def starte(arbeit, lesen=None):
    """Nur ein Auftrag gleichzeitig. lesen = {"gratis": ...} bei einem Lauf durch die Warteschlange."""
    with schloss:
        if status["laeuft"]:
            return False
        status.update(laeuft=True, fertig=0, gesamt=0, schritt=0, text="Startet", durchgang="", letzte=None, log=[])
    stopp.clear()
    kb._leer.clear()
    if lesen is not None:
        merke_lauf(grund="", text="", **lesen)

    def rahmen():
        start = time.time()
        kb.protokolliere("lauf_start")
        grund = "fertig"
        try:
            arbeit()
            status["text"] = "Fertig"
        except Abbruch:
            status["text"], grund = "Angehalten", "angehalten"
        except (SystemExit, Exception) as e:  # kb bricht mit sys.exit und Klartext ab
            status["text"], grund = f"Gestoppt: {e}", "limit" if isinstance(e, kb.AmLimit) else "fehler"
        if lesen is not None:
            merke_lauf(grund=grund, text=status["text"][:300])
        log(status["text"])
        kb.protokolliere("lauf", ergebnis=status["text"][:300], sek=round(time.time() - start))
        status["laeuft"] = False

    threading.Thread(target=rahmen, daemon=True).start()
    return True


def reihe():
    """Was als Naechstes gelesen wird, in dieser Reihenfolge. Frueher stand die Auswahl im Tagesplan."""
    gespeichert = kb.einst.get("reihe", kb.einst.get("taeglich", {}).get("buecher", []))
    return [b for b in gespeichert if b in buecher()]


_reihe_sperre = threading.Lock()


def reihe_setzen(namen, vorher=None):
    """vorher = die Liste, die der Absender vor sich hatte: was andere inzwischen dazu- oder weggenommen haben, bleibt so."""
    if not isinstance(namen, list) or not isinstance(vorher, (list, type(None))):
        raise ValueError("unbekannte Anfrage")
    namen = [str(n) for n in namen]
    with _reihe_sperre:
        if vorher is not None:
            jetzt, alt = reihe(), {str(n) for n in vorher}
            namen = [n for n in namen if n in jetzt or n not in alt] + [n for n in jetzt if n not in alt]
        kb.einst["reihe"] = [b for b in dict.fromkeys(namen) if b in buecher()]
        kb.speichere_einst()


def offene(buch):
    return [b for b in sorted((kb.QUELLE / buch).glob("*.jpg"))
            if not all((kb.AUS / buch / f"{b.stem}_{k}.json").exists() for k in kb.teile(buch, b.name))]


def lauf(auswahl):
    """Buchweise in Durchgaengen: vorbereiten, alle Seiten 1. Lesung, alle Seiten 2. Lesung, dann abschliessen.
    So bleibt ein lokales Modell geladen, bis das ganze Buch damit gelesen ist.
    auswahl: feste Liste oder Funktion; Umsortieren wirkt ab dem naechsten Buch."""
    liste = auswahl if callable(auswahl) else lambda: auswahl
    versucht, wartet = set(), {}
    try:
        while True:
            for b in [b for b in wartet if not kb.zweitleser_offen(b)]:  # inzwischen gewaehlt
                versucht.difference_update(wartet.pop(b))
            buch = next((b for b in liste() if any(s not in versucht for s in offene(b))), None)
            if buch is None:
                break
            scans = [s for s in offene(buch) if s not in versucht]
            versucht.update(scans)
            if lies_buch(buch, scans):
                wartet[buch] = scans
    finally:
        kb.gesamt_alle(pdf_fuer=sorted({s.parent.relative_to(kb.QUELLE).as_posix() for s in versucht} | set(liste())))


def durchgang(name, scans, parallel, arbeit, danach=lambda scan, ergebnis: None):
    """Alle Scans eines Buchs einmal; eine Seite darf den Lauf nicht anhalten."""
    status.update(durchgang=name, gesamt=len(scans), fertig=0)
    pool, rest, laufend = ThreadPoolExecutor(parallel), list(scans), {}
    try:
        while rest or laufend:
            while rest and len(laufend) < parallel:
                s = rest.pop(0)
                laufend[pool.submit(arbeit, s)] = s
            for auftrag in wait(laufend, return_when=FIRST_COMPLETED).done:
                s = laufend.pop(auftrag)
                danach(s, auftrag.result())
                status["fertig"] += 1
    finally:
        pool.shutdown(wait=True, cancel_futures=True)  # angefangene Aufrufe zu Ende bringen, keine neuen


def lies_buch(buch, scans):
    richter = kb.schiri()
    weg = set()  # in einem Durchgang nicht lesbar: in den folgenden auslassen

    def merke(s, ausgelassen):
        for n, grund in ausgelassen:
            weg.add(s)
            log(f"{s.parent.name}: {n} uebersprungen ({grund})")

    def schluss(s, ausgelassen):
        merke(s, ausgelassen)
        if not ausgelassen:
            log(f"{s.parent.name}: {s.stem} fertig")
        kb.gesamt(buch)  # Gesamtdateien laufen mit

    status.update(schritt=1, text="Scan vorbereiten", buch=buch, seite="")

    def vorbereiten(s):
        if stopp.is_set():
            raise Abbruch
        try:  # kaputte Dateien zeigen sich, bevor ein Modell geladen wird
            list(kb.haelften(s, kb.teile(buch, s.name)))
            return []
        except OSError as e:
            return [(s.name, str(e))]

    durchgang("Vorbereiten", scans, PARALLEL, vorbereiten, merke)
    def lesung(i, m, welche=None):  # ein lokales Modell bekommt eine Seite nach der anderen
        durchgang(f"{i}. Lesung", [s for s in welche or scans if s not in weg], 1 if kb.lokal(m) else PARALLEL,
                  lambda s: kb.verarbeite(s, bis=i), merke)

    proben = kb.probe_scans(buch, [s for s in scans if s not in weg])
    if proben:
        lesung(1, kb.leser(buch)[0], proben)
    status.update(durchgang="2. Leser vergleichen")
    zeile = kb.zweitleser_pruefen(buch, [s for s in scans if s not in weg])
    if zeile:
        log(zeile)
    lesung(1, kb.leser(buch)[0])
    if kb.zweitleser_offen(buch):  # ohne die Wahl gibt es keine 2. Lesung; die 1. ist schon gespeichert
        log(f"{buch.split('/')[-1]}: wartet auf deine Wahl des 2. Lesers")
        return True
    for i, m in enumerate(kb.leser(buch)[1:], 2):
        lesung(i, m)
    durchgang("Abschluss", [s for s in scans if s not in weg], 1 if kb.lokal(richter) else PARALLEL, kb.verarbeite, schluss)


def neu_scannen(buch, name):
    neu = kb.AUS / buch / "neu"
    ablegen(buch, name, neu, "verworfen")
    stamm, kurz = name.rsplit("_", 1)
    status["gesamt"] = 1
    status.update(schritt=1, text="Scan vorbereiten", buch=buch, seite=name)
    for n, grund in kb.verarbeite(kb.QUELLE / buch / f"{stamm}.jpg", ordner=neu, nur=kurz, einzeln=True):
        raise RuntimeError(f"{n} nicht lesbar: {grund}")
    status["fertig"] = 1


def dateien(ordner, name):
    return [*ordner.glob(f"{name}.*"), *ordner.glob(f"roh/{name}.*")]


def stempel():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")  # zwei in derselben Sekunde ueberschreiben sich nicht


def ablegen(buch, name, ordner, grund):
    """Nichts loeschen: alte Fassungen wandern nach versionen/<seite>/<zeit>-<grund>/."""
    alte = dateien(ordner, name)
    if alte:
        ziel = kb.AUS / buch / "versionen" / name / f"{stempel()}-{grund}"
        for f in alte:
            z = ziel / f.relative_to(ordner)
            z.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(f, z)


def entscheide(buch, name, nehmen):
    with kb.sperre(buch):
        _entscheide(buch, name, nehmen)


def _entscheide(buch, name, nehmen):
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


class Konflikt(Exception):
    """Jemand anderes hat die Seite gespeichert, seit der Editor geoeffnet wurde."""


def speichere_korrektur(buch, name, text, wer, basis=None):
    """basis = wie viele Fassungen es beim Oeffnen gab; None speichert ohne Pruefung."""
    with kb.sperre(buch):
        _speichere_korrektur(buch, name, text, wer, basis)


def _speichere_korrektur(buch, name, text, wer, basis):
    text = text.replace("\r\n", "\n").strip()
    if not text or not (kb.AUS / buch / f"{name}.json").exists():
        raise ValueError("leerer Text oder Seite noch nicht verarbeitet")
    ziel = kb.korrektur(buch, name)
    verlauf = korrektur_verlauf(buch, name)
    if basis is not None and verlauf and basis != len(verlauf) and verlauf[-1]["text"] != text:
        letzte = verlauf[-1]
        raise Konflikt({"fehler": f"{letzte['wer']} hat diese Seite inzwischen gespeichert", "wer": letzte["wer"],
                        "wann": letzte["wann"], "text": letzte["text"], "fassung": len(verlauf)})
    if ziel.exists():  # fruehere Korrektur aufheben
        alt = kb.AUS / buch / "versionen" / name / f"{stempel()}-korrektur.txt"
        alt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ziel, alt)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    verlauf.append({"wer": wer, "wann": time.strftime("%d.%m.%Y %H:%M"), "text": text})
    kb.schreibe(ziel.with_suffix(".json"), json.dumps(verlauf, ensure_ascii=False))
    kb.schreibe(ziel, text)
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


def lesungen(buch, name):
    """Was jeder Leser fuer sich zurueckgegeben hat."""
    return [{"modell": d.get("modell", "?"), "text": kb.klartext(d)}
            for d in map(lies, sorted((kb.AUS / buch / "roh").glob(f"{name}.*.json"))) if d and "eintraege" in d]


def seite(buch, name):
    with kb.sperre(buch):
        return _seite(buch, name)


def _seite(buch, name):
    alt, neu = lies(kb.AUS / buch / f"{name}.json"), lies(kb.AUS / buch / "neu" / f"{name}.json")
    teil = lambda d: d and {"text": kb.klartext(d), "kennzahlen": kb.kennzahlen(d), "warnungen": d["warnungen"],
                            "modelle": d.get("modelle", []),
                            "unsicher": [u for e in d["eintraege"] for u in e.get("unsicher") or [] if isinstance(u, str)]}
    diff = list(difflib.ndiff(kb.klartext(alt).split(), kb.klartext(neu).split())) if alt and neu else []
    verlauf = korrektur_verlauf(buch, name) if alt and alt.get("korrigiert") else []
    gelesen = lesungen(buch, name)
    return {"unterschiede": kb.unterschiede(gelesen[0]["text"], gelesen[1]["text"]) if len(gelesen) > 1 else [],
            "fassung": len(korrektur_verlauf(buch, name)), "autoren": autoren(kb.klartext(alt), verlauf) if verlauf else [],
            "stand": [{"wer": s["wer"], "wann": s["wann"]} for s in verlauf[-1:]],
            "lesungen": gelesen, "korrektur": alt and alt.get("korrigiert"), "alt": teil(alt), "neu": teil(neu), "diff": [t for t in diff if t[0] != "?"]}


def plan():
    return {"an": False, "zeit": "09:15", "gratis": False, **kb.einst.get("taeglich", {}), "buecher": reihe()}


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


def lese_reihe(gratis):
    return starte(lambda: (setattr(kb, "nur_gratis", gratis), lauf(reihe)), lesen={"gratis": gratis})


def weiter_faellig(an, letzter, jetzt):
    """Nach einem Neustart sofort, nach einem Limit eine Stunde spaeter. Angehalten bleibt angehalten."""
    wartezeit = {"unterbrochen": 0, "limit": 3600}.get(letzter.get("grund"))
    return bool(an) and wartezeit is not None and jetzt - letzter.get("zeit", 0) >= wartezeit


def planer_schritt():
    letzter = kb.einst.get("letzter_lauf", {})
    if not status["laeuft"] and weiter_faellig(kb.einst.get("weiterlesen"), letzter, time.time()):
        kb.abgleichen()
        if reihe():
            lese_reihe(letzter.get("gratis", False))
            return
    p = plan()
    if not faellig(p, time.localtime()) or status["laeuft"]:
        return
    kb.abgleichen()
    kb.einst.setdefault("reihe", p["buecher"])  # alte Auswahl uebernehmen, bevor sie aus dem Plan faellt
    kb.einst["taeglich"] = {**p, "zuletzt": time.strftime("%Y-%m-%d")}
    kb.speichere_einst()
    if reihe():
        lese_reihe(p["gratis"])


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
            e = konten.einladung(q.get("token", ""))
            return self.antwort({"name": e["name"], "reset": bool(e.get("reset"))})
        elif self.path == "/vergessen":
            konten.vergessen(q.get("wer", ""))
            return self.antwort({"ok": True})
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
        if self.path == "/mcp":  # kein dauerhafter Datenstrom
            return self.antwort({}, code=405)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":  # ohne Daten; die Seite zeigt Anmeldung oder Oberflaeche
            return self.antwort((kb.HIER / "gui.html").read_bytes(), "text/html; charset=utf-8",
                                kopf={"X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        if u.path in ("/logo.png", "/favicon.png"):
            return self.antwort((kb.HIER / u.path[1:]).read_bytes(), "image/png")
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
            elif u.path == "/dienste":
                self.antwort({"dienste": kb.dienste_liste(), "rollen": kb.einst.get("rollen", {})})
            elif u.path == "/modelle":
                self.antwort(kb.modelle_von(q.get("dienst", "")))
            elif u.path == "/status":
                text = status.get("pause") or status["text"]
                if status["laeuft"] and stopp.is_set():
                    text = "Wird angehalten, laufende Antworten werden noch gespeichert …"
                self.antwort({**status, "text": text, "letzter": kb.einst.get("letzter_lauf", {}),
                              "weiterlesen": bool(kb.einst.get("weiterlesen")), "verbrauch": kb.verbrauch(), "gratis": kb.GRATIS, "limit": kb.GRATIS_LIMIT,
                              "wartet": [b for b in list(kb.einst.get("zweitleser", {})) if kb.zweitleser_offen(b)]})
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
                ordner = kb.AUS / q["buch"] / "_gesamt"
                with kb.sperre(q["buch"]):
                    pdf, text = ordner / "buch.pdf", ordner / "buch.md"
                    # nach Korrekturen ist die PDF alt: erst beim Herunterladen neu setzen
                    if name == "buch.pdf" and text.exists() and (not pdf.exists() or pdf.stat().st_mtime_ns < text.stat().st_mtime_ns):
                        kb.gesamt(q["buch"], pdf=True)
                    inhalt = (ordner / name).read_bytes()
                self.antwort(inhalt, typ, datei=f"{Path(q['buch']).name} - {name}")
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
            elif u.path == "/vergleich":
                if q.get("buch") not in buecher():
                    raise ValueError("unbekanntes Buch")
                self.antwort(kb.einst.get("zweitleser", {}).get(q["buch"], {}))
            elif u.path == "/seitenwahl":
                buch = q.get("buch")
                if buch not in buecher():
                    raise ValueError("unbekanntes Buch")
                p = kb.einst.get("proben", {}).get(buch, {})
                self.antwort({"seiten": kb.seitennamen(buch), "tests": kb.tests_zahl(buch), "gewaehlt": p.get("seiten", []), "entscheider": p.get("entscheider", ""),
                              "teilnehmer": kb.kandidaten(), "richter": kb.wahl("schiedsrichter", kb.SCHIEDSRICHTER)})
            elif u.path == "/tests":
                self.antwort(kb.tests_laden(*self.ziel(q)))
            elif u.path == "/probebild":
                buch, name = self.ziel(q)
                stamm, kurz = name.rsplit("_", 1)
                bild = next(b for k, _, b in kb.haelften(kb.QUELLE / buch / f"{stamm}.jpg", kb.teile(buch, f"{stamm}.jpg")) if k == kurz)
                klein = Image.open(io.BytesIO(bild))
                klein.thumbnail((520, 520))
                puffer = io.BytesIO()
                klein.save(puffer, "JPEG", quality=80)
                self.antwort(puffer.getvalue(), "image/jpeg")
            elif u.path == "/ki":
                self.antwort(ki_stand())
            elif u.path == "/auswertung":
                self.antwort({**auswertung.statistik(), "fehlerliste": auswertung.fehler(anzahl=20)})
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
        except Exception as e:  # nie die Verbindung wortlos abbrechen
            traceback.print_exc()
            self.antwort({"fehler": f"Unerwarteter Fehler: {e}"}, code=500)

    def do_POST(self):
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
            elif self.path == "/konto-aendern":
                konten.aendern(str(q.get("alt", "")), ich["name"], q.get("name", ""), q.get("email", ""), q.get("rolle", ""))
            elif self.path == "/zuruecksetzen":
                return self.antwort(konten.zuruecksetzen(str(q.get("name", "")), str(q.get("adresse", ""))))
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
            elif self.path == "/testmail":
                konten.testmail(q.get("an", ""))
            elif self.path in ("/dienst", "/dienst-weg", "/rollen"):
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                if self.path == "/dienst":
                    return self.antwort({"ok": True, "id": kb.dienst_speichern(str(q.get("dienst", "")), str(q.get("url", "")),
                                        str(q.get("key", "")), str(q.get("name", "")), bool(q.get("lokal")))})
                elif self.path == "/dienst-weg":
                    kb.dienst_entfernen(str(q.get("dienst", "")))
                else:
                    kb.rollen_speichern(q)
            elif self.path == "/favorit":
                return self.antwort({"favoriten": kb.favorit_setzen(str(q.get("modell", "")), bool(q.get("an")))})
            elif self.path == "/zweitleser":  # auch waehrend eines Laufs: ein wartendes Buch kommt dann noch dran
                kb.zweitleser_festlegen(str(q.get("buch", "")), str(q.get("modell", "")))
            elif self.path == "/proben":
                kb.proben_speichern(str(q.get("buch", "")), q.get("seiten"), q.get("entscheider"))
            elif self.path in ("/pruefung", "/modelltest", "/urteil"):
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                if self.path == "/pruefung":
                    kb.pruefung_speichern(q)
                elif self.path == "/urteil":
                    seite_ = self.ziel(q)
                    if len(kb.tests_laden(*seite_)["tests"]) < 2:
                        raise ValueError("zum Vergleichen braucht die Seite mindestens zwei Tests")
                    kb.nur_gratis = False
                    starte(lambda: kb.urteil(*seite_))
                else:
                    modell = str(q.get("modell", ""))
                    if not kb.bekanntes_modell(modell):
                        raise ValueError("unbekanntes Modell")
                    seite_ = self.ziel(q) if "seite" in q else ()  # ohne Seite waehlt der Test selbst
                    kb.nur_gratis = False
                    starte(lambda: kb.modelltest(modell, *seite_))
            elif self.path == "/stopp":
                stopp.set()
                if status["laeuft"] and kb.einst.get("letzter_lauf", {}).get("grund") == "":
                    merke_lauf(grund="angehalten", text="Angehalten")  # auch wenn der Server jetzt ausgeht
            elif self.path == "/weiterlesen":
                kb.einst["weiterlesen"] = bool(q.get("an"))
                kb.speichere_einst()
            elif self.path == "/start":
                if not status["laeuft"]:
                    kb.abgleichen()
                auswahl = [b for b in q["buecher"] if b in buecher()] if "buecher" in q else reihe
                if not (auswahl() if callable(auswahl) else auswahl):
                    raise ValueError("kein Buch ausgewaehlt")
                if status["laeuft"]:
                    raise ValueError("es laeuft schon ein Auftrag")
                gratis = bool(q.get("gratis"))
                if callable(auswahl):
                    lese_reihe(gratis)
                else:
                    starte(lambda: (setattr(kb, "nur_gratis", gratis), lauf(auswahl)))
            elif self.path == "/reihe":  # auch waehrend eines Laufs
                reihe_setzen(q["buecher"], q.get("vorher"))
            elif self.path == "/neu":
                buch, name = self.ziel(q)
                if status["laeuft"]:
                    raise ValueError("es laeuft schon ein Auftrag")
                gratis = bool(q.get("gratis"))
                starte(lambda: (setattr(kb, "nur_gratis", gratis), neu_scannen(buch, name)))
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
                ziel = self.ziel(q)
                if "tags" in q:
                    return self.antwort({"tags": ablage.tags_setzen(*ziel, q["tags"])})
                return self.antwort({"tags": ablage.tags_aendern(*ziel, q.get("dazu", []), q.get("weg", []))})
            elif self.path == "/tagvorschlag":
                buch, name = self.ziel(q)
                vorhandene = sorted({t for b in buecher() for l in ablage.tags(b).values() for t in l})
                return self.antwort({"tags": ablage.vorschlag(buch, name, vorhandene, q.get("gratis") is not False)})
            elif self.path == "/korrektur":
                basis = q.get("basis")
                speichere_korrektur(*self.ziel(q), q["text"], ich["name"], None if basis is None else int(basis))
            elif self.path == "/quelle":
                if status["laeuft"]:
                    raise ValueError("erst den laufenden Auftrag abwarten")
                kb.ordner_aendern(q["quelle"].strip(), q.get("ausgabe", "").strip())
            elif self.path == "/plan":
                plan_speichern(q)
            else:
                return self.antwort({}, code=404)
            self.antwort({"ok": True})
        except Konflikt as e:
            self.antwort(e.args[0], code=409)
        except (ValueError, KeyError, TypeError, OSError) as e:
            self.antwort({"fehler": str(e)}, code=400)
        except Exception as e:  # nie die Verbindung wortlos abbrechen
            traceback.print_exc()
            self.antwort({"fehler": f"Unerwarteter Fehler: {e}"}, code=500)


def start():
    konten.lade(kb.DATEN)
    if kb.einst.get("letzter_lauf", {}).get("grund") == "":  # lief noch, als der Server ausging
        kb.einst["letzter_lauf"].update(grund="unterbrochen", text="Unterbrochen (Server neu gestartet)")  # Zeit: die des Laufs
        kb.speichere_einst()
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    threading.Thread(target=planer, daemon=True).start()
    print(f"Oberflaeche auf {BIND}:{PORT}, {PARALLEL} Seiten gleichzeitig")
    if konten.einrichtungscode:
        print(f"Noch kein Konto. Einrichtungscode fuer den Admin: {konten.einrichtungscode}", flush=True)
    return server


if __name__ == "__main__":
    start().serve_forever()
