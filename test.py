"""Ende-zu-Ende-Test ohne Kosten: Server wie im Container, OmniRoute und lokale Dienste als Attrappen.

python test.py   (braucht requests und pillow)
"""
import io, json, os, subprocess, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from PIL import Image, ImageDraw

HIER = Path(__file__).parent
sys.path.insert(0, str(HIER / "app"))
import hochladen
PASSWORT = "test-passwort-123"
TOR = {"X-KB": "1"}
GEFRAGT = []  # (Modell, mit Schluessel) in der Reihenfolge der Anfragen
KAPUTT = set()  # Modelle, deren Antwort abgeschnitten kommt


class Attrappe(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, code, d):
        roh = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def do_GET(self):
        self.antwort(200, {"data": [{"id": "leser-a"}, {"id": "leser-b"}]})

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        GEFRAGT.append((q["model"], self.headers.get("Authorization")))
        time.sleep(1)  # so lange "denkt" das Modell
        if q["model"] in KAPUTT:
            return self.antwort(200, {"choices": [{"finish_reason": "length", "message": {"content": ""}}]})
        inhalt = {"eintraege": [{"text": "Anna Meyer", "personen": [{"name": "Anna Meyer", "rolle": "x"}]}], "tags": ["Meyer", "Taufen"], "bester": 2, "grund": "passt"}
        self.antwort(200, {"choices": [{"message": {"content": json.dumps(inhalt)}}], "usage": {}})


def scan(pfad, falz, farbe):
    im = Image.new("L", (600, 400), 255)
    stift = ImageDraw.Draw(im)
    stift.text((20, farbe), "Scan", fill=0)
    if falz:
        stift.rectangle((290, 0, 305, 400), fill=60)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    im.save(pfad)


def pruefe_mcp(basis, admin, mitglied, sende, ziel):
    """Lesender Zugang fuer KI-Assistenten: nur mit Schluessel, den nur der Admin erzeugt."""
    def rpc(schluessel, methode, params=None, nr=1, **kopf):
        q = {"jsonrpc": "2.0", "method": methode, "params": params or {}, **({} if nr is None else {"id": nr})}
        return requests.post(basis + "/mcp", json=q, headers={"Authorization": "Bearer " + schluessel, **kopf}, timeout=60)

    assert rpc("egal", "tools/list").status_code == 401  # ohne Schluessel ist der Zugang zu
    assert sende("/mcp-schluessel", {"an": True}, mitglied).status_code == 403
    s = sende("/mcp-schluessel", {"an": True}).json()["schluessel"]
    assert admin.get(basis + "/plan", timeout=20).json()["mcp"]
    assert rpc("falsch", "tools/list").status_code == 401
    assert requests.post(basis + "/mcp", json={}, cookies=admin.cookies, timeout=20).status_code == 401  # Anmeldung reicht nicht
    assert rpc(s, "tools/list", Origin="http://boese.example").status_code == 403
    assert rpc(s, "initialize", {"protocolVersion": "2025-03-26"}).json()["result"]["protocolVersion"] == "2025-03-26"
    assert rpc(s, "notifications/initialized", nr=None).status_code == 202
    assert [w["name"] for w in rpc(s, "tools/list").json()["result"]["tools"]] == ["buecher", "suche", "seite", "scan", "statistik", "fehler"]

    def ruf(name, **a):
        return rpc(s, "tools/call", {"name": name, "arguments": a}).json()["result"]

    lies = lambda name, **a: json.loads(ruf(name, **a)["content"][0]["text"])
    assert lies("buecher")[0]["buch"] == ziel["buch"]
    t = lies("suche", suche="Meyer Maria")
    assert t["treffer_gesamt"] == 1 and t["treffer"][0]["link"].startswith(basis + "/#buch="), t
    d = lies("seite", **ziel)
    assert d["von_hand_geprueft"] and "Meier" in d["text"] and d["quelle"]["haelfte"] == "links", d
    assert ruf("scan", **ziel)["content"][0]["mimeType"] == "image/jpeg"
    assert ruf("seite", buch="../..", seite="x")["isError"]
    # Auswertung: die Anfragen des Laufs stehen im Protokoll, die Korrektur liefert die Genauigkeit
    a = lies("statistik")
    assert sum(m["ok"] for m in a["modelle"]) >= 22 and all(m["erfolg"] == 1 for m in a["modelle"] if m["anfragen"]), a["modelle"]
    assert a["endergebnis"]["seiten_korrigiert"] == 1 and a["je_buch"] and a["laeufe"][0]["ergebnis"] == "Fertig", a
    assert lies("statistik", buch=ziel["buch"])["modelle"] and ruf("statistik", buch="../..")["isError"]
    assert lies("fehler")["gesamt"] == 0
    assert admin.get(basis + "/auswertung", timeout=60).json()["fehlerliste"]["gesamt"] == 0
    assert mitglied.get(basis + "/auswertung", timeout=20).status_code == 403
    assert sende("/mcp-schluessel", {"an": False}).ok and rpc(s, "tools/list").status_code == 401


def pruefe_hochladen(t, basis, admin, sende):
    """Stueckweise, ZIP und 7z, Rechte, nichts ueberschreiben, keine Pfade nach draussen."""
    def lade(wer, pfad, roh, ziel="", stueck=1000):
        kennung = os.urandom(16).hex()
        for offset in range(0, len(roh), stueck):
            r = wer.post(basis + "/hochladen", data=roh[offset:offset + stueck], headers=TOR, timeout=60,
                         params={"id": kennung, "offset": offset, "ende": int(offset + stueck >= len(roh)), "pfad": pfad, "ziel": ziel})
            if not r.ok:
                break
        return r

    def bild(art="JPEG", grau=200):
        puffer = io.BytesIO()
        Image.new("L", (60, 40), grau).save(puffer, art)
        return puffer.getvalue()

    scans = t / "scans"
    token = sende("/einladen", {"name": "Dora", "rolle": "mitglied", "adresse": basis}).json()["link"].split("=")[1]
    dora = requests.Session()
    assert sende("/annehmen", {"token": token, "passwort": "dora-passwort-1"}, dora).ok
    assert lade(dora, "a.jpg", bild(), "Neu/Buch").status_code == 403
    assert sende("/rechte", {"name": "Dora", "hochladen": True}, dora).status_code == 403
    assert sende("/rechte", {"name": "Dora", "hochladen": True}).ok

    r = lade(dora, "a.jpg", bild(), "Neu/Buch", stueck=100)
    assert r.ok and r.json()["neu"] == 1 and (scans / "Neu/Buch/a.jpg").read_bytes() == bild(), r.text
    assert lade(dora, "a.jpg", bild(), "Neu/Buch").json()["vorhanden"] == 1
    assert lade(dora, "a.jpg", bild(grau=10), "Neu/Buch").json()["uebersprungen"]
    assert (scans / "Neu/Buch/a.jpg").read_bytes() == bild()  # nie ueberschreiben
    assert lade(dora, "lose.jpg", bild()).status_code == 400  # ohne Ordner
    assert lade(dora, "Buch C/scan.png", bild("PNG")).json()["neu"] == 1
    assert (scans / "Buch C/scan.png").exists() and (scans / "Buch C/scan.jpg").exists()

    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr("Taufen Müller/s1.jpg", bild())
        z.writestr("../../boese.jpg", bild())
        z.writestr("/absolut/x.jpg", bild())
        z.writestr("Taufen Müller/Thumbs.db", b"x")
        z.writestr("Taufen Müller/kaputt.jpg", b"kein Bild")
    r = lade(admin, "paket.zip", puffer.getvalue()).json()
    assert r["neu"] == 2 and len(r["uebersprungen"]) == 3, r
    assert (scans / "Taufen Müller/s1.jpg").exists() and (scans / "absolut/x.jpg").exists()
    assert not list(t.rglob("boese.jpg"))

    (t / "pack" / "Trauungen Köln").mkdir(parents=True)
    (t / "pack" / "Trauungen Köln" / "s2.jpg").write_bytes(bild())
    subprocess.run([hochladen._bsdtar(), "-cf", str(t / "p.7z"), "--format", "7zip", "-C", str(t / "pack"), "."], check=True)
    r = lade(admin, "p.7z", (t / "p.7z").read_bytes(), "Ort")
    assert r.ok and r.json()["neu"] == 1 and (scans / "Ort/Trauungen Köln/s2.jpg").exists(), r.text
    assert lade(admin, "kaputt.rar", b"kein Archiv").status_code == 400
    assert not list((scans / ".hochladen").iterdir())
    namen = [b["name"] for b in admin.get(basis + "/buecher", timeout=20).json()["buecher"]]
    assert {"Neu/Buch", "Buch C", "Taufen Müller", "Ort/Trauungen Köln"} <= set(namen), namen


def main():
    attrappe = ThreadingHTTPServer(("127.0.0.1", 0), Attrappe)
    threading.Thread(target=attrappe.serve_forever, daemon=True).start()
    fake = f"http://127.0.0.1:{attrappe.server_port}"
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        gpu_buch, anderes = "Ort/Beerdigte 1801-1859", "Ort/Beerdigte 1964-2004"
        for i in range(6):
            scan(t / "scans" / anderes / f"Bild_{i}.jpg", falz=i > 0, farbe=20 + i * 9)
        (t / "config").mkdir()
        port = 18377
        env = {**os.environ, "KL_BIND": "127.0.0.1", "KL_PORT": str(port), "KL_PARALLEL": "3",
               "KL_DATEN": str(t / "config"), "KL_QUELLE": str(t / "scans"), "KL_AUSGABE": str(t / "aus"),
               "OMNIROUTE_URL": fake, "OMNIROUTE_API_KEY": "x"}
        def starte_server():
            p = subprocess.Popen([sys.executable, str(HIER / "app" / "gui.py")], env=env, stdout=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace")
            code = []
            def lesen():
                for zeile in p.stdout:
                    if "Einrichtungscode" in zeile:
                        code.append(zeile.split()[-1])
            threading.Thread(target=lesen, daemon=True).start()
            return p, code

        server, code = starte_server()
        basis = f"http://127.0.0.1:{port}"
        admin = requests.Session()
        hole = lambda p, **kw: admin.get(basis + p, timeout=20, **kw)
        sende = lambda p, d, wer=admin: wer.post(basis + p, json=d, headers=TOR, timeout=20)

        def warte():
            for _ in range(200):
                s = hole("/status").json()
                if not s["laeuft"]:
                    return s
                time.sleep(0.2)
            raise AssertionError("Lauf wird nicht fertig")

        def modelle(buch, name):
            return json.loads((t / "aus" / buch / f"{name}.json").read_text(encoding="utf-8"))["modelle"]

        try:
            for _ in range(50):
                try:
                    hole("/ich")
                    break
                except requests.ConnectionError:
                    time.sleep(0.2)
            # ohne Anmeldung nur die leere Seite, keine Daten
            assert hole("/").status_code == 200
            for bild in ("/logo.png", "/favicon.png"):
                assert hole(bild).content.startswith(b"\x89PNG"), bild
            for pfad in ("/status", "/buecher", "/mitglieder", "/seite"):
                assert hole(pfad).status_code == 401, pfad
            assert sende("/start", {}).status_code == 401
            # erster Start: Admin nur mit dem Code aus dem Protokoll
            assert hole("/ich").json() == {"einrichtung": True} and code
            konto = {"name": "Chef", "passwort": PASSWORT}
            assert sende("/einrichten", {**konto, "code": "falsch"}).status_code == 400
            assert sende("/einrichten", {**konto, "code": code[0], "passwort": "kurz"}).status_code == 400
            r = sende("/einrichten", {**konto, "code": code[0]})
            assert r.ok and "HttpOnly" in r.headers["Set-Cookie"], r.text
            assert sende("/einrichten", {**konto, "name": "Zweiter", "code": code[0]}, requests.Session()).status_code == 400
            assert hole("/ich").json() == {"name": "Chef", "rolle": "admin", "hochladen": True}
            assert admin.post(basis + "/start", json={}, timeout=20).status_code == 403  # ohne X-KB
            gast = requests.Session()
            assert sende("/anmelden", {**konto, "passwort": "falsch"}, gast).status_code == 400
            # Einladung: Link gilt einmal
            assert sende("/einladen", {"name": "Berta", "rolle": "mitglied", "adresse": "javascript:x"}).status_code == 400
            link = sende("/einladen", {"name": "Berta", "email": "b@example.org", "rolle": "mitglied", "adresse": basis}).json()["link"]
            token = link.split("#einladung=")[1]
            mitglied = requests.Session()
            assert sende("/einladung", {"token": token}, mitglied).json()["name"] == "Berta"
            assert sende("/annehmen", {"token": token, "passwort": "berta-passwort-1"}, mitglied).ok
            assert sende("/annehmen", {"token": token, "passwort": "berta-passwort-1"}, gast).status_code == 400
            # Mitglied: lesen ja, verwalten nein
            assert mitglied.get(basis + "/buecher", timeout=20).ok
            for pfad in ("/mitglieder",):
                assert mitglied.get(basis + pfad, timeout=20).status_code == 403, pfad
            for pfad in ("/start", "/neu", "/quelle", "/plan", "/weiterlesen", "/reihe", "/einladen", "/entfernen", "/postausgang", "/entscheiden", "/urteil", "/modelltest"):
                assert sende(pfad, {}, mitglied).status_code == 403, pfad
            gespeichert = json.loads((t / "config" / "konten.json").read_text(encoding="utf-8"))
            assert PASSWORT not in json.dumps(gespeichert) and token not in json.dumps(gespeichert)

            # feste Ordner
            assert sende("/quelle", {"quelle": str(t)}).status_code == 400
            assert hole("/plan").json()["fest"]

            buecher = hole("/buecher").json()["buecher"]
            assert [(b["name"], b["gesamt"]) for b in buecher] == [(anderes, 11)], buecher  # 1 ganzes Blatt + 5 Doppelseiten

            # paralleler Lauf: 11 Seiten x 2 Lesungen x 1 s waeren nacheinander 22 s
            start = time.time()
            assert sende("/start", {"buecher": [anderes], "gratis": True}).ok
            s = warte()
            dauer = time.time() - start
            assert s["text"] == "Fertig" and s["fertig"] == 6 and dauer < 15, (s, dauer)
            assert s["letzte"]["buch"] == anderes and hole("/seite", params=s["letzte"]).json()["alt"], s["letzte"]
            assert sum(v["n"] for v in s["verbrauch"].values()) == 22, s["verbrauch"]  # Zaehler ohne Verluste
            assert hole("/buecher").json()["buecher"][0]["fertig"] == 11
            # Warteschlange: Unbekanntes und Doppeltes faellt weg; /start ohne Auswahl liest sie
            assert sende("/reihe", {"buecher": "x"}).status_code == 400
            assert sende("/reihe", {"buecher": []}).ok and sende("/start", {"gratis": True}).status_code == 400
            assert sende("/reihe", {"buecher": [anderes, "gibtsnicht", anderes]}).ok
            assert hole("/buecher").json()["reihe"] == [anderes]
            # wer mit altem Stand speichert, loescht nicht, was ein anderer eingereiht hat
            assert sende("/reihe", {"buecher": [], "vorher": []}).ok and hole("/buecher").json()["reihe"] == [anderes]
            assert sende("/reihe", {"buecher": [], "vorher": [anderes]}).ok and hole("/buecher").json()["reihe"] == []
            assert sende("/reihe", {"buecher": [anderes]}).ok
            assert sende("/start", {"gratis": True}).ok and warte()["text"] == "Fertig"
            # Korrektur: festgehalten wird, wer welches Wort geschrieben hat
            ziel_seite = {"buch": anderes, "seite": "Bild_1_l"}
            assert sende("/korrektur", {**ziel_seite, "text": "Anna Maria Meyer"}, mitglied).ok
            assert sende("/korrektur", {**ziel_seite, "text": "Anna Maria Meier"}).ok
            d = hole("/seite", params=ziel_seite).json()
            assert d["autoren"][-3:] == [None, "Berta", "Chef"] or d["autoren"][-2:] == ["Berta", "Chef"], d
            assert d["stand"][0]["wer"] == "Chef"
            # Uebersicht, Suche (auch in der Korrektur), Tags, Vorschlag und Vorschaubild
            index = lambda q="": hole("/index", params={"q": q}).json()
            assert len(index()) == 11 and all(e["gelesen"] and "text" not in e for e in index())
            treffer = index("meier maria")
            assert [e["seite"] for e in treffer] == ["Bild_1_l"] and "Meier" in treffer[0]["auszug"], treffer
            assert all(e["auszug"] for e in hole("/index").json() if e["gelesen"])
            assert not index("gibtesnicht")
            # andere Schreibweise: Meyer findet Meier, aber nicht alles Aehnliche
            assert [e["seite"] for e in index("meyer maria")] == ["Bild_1_l"] and index("mayer") and not index("mauer")
            import ablage
            assert len({ablage.form(w) for w in ("Meyer", "Meier", "Mayer", "Maier")}) == 1
            assert ablage.form("Schmidt") == ablage.form("Schmid") and ablage.form("Catharina") == ablage.form("Katharine")
            assert ablage.form("Meyer") != ablage.form("Mauer") and ablage.form("Müller") != ablage.form("Möller")
            assert ablage.stelle_von("meyer", "otto altmeier", "otto altmeier") is not None
            pruefe_mcp(basis, admin, mitglied, sende, ziel_seite)
            r = sende("/tags", {**ziel_seite, "tags": [" Taufe  Nord ", "taufe nord", "", "x" * 99]}, mitglied)
            assert r.json()["tags"] == ["taufe nord", "x" * 40] or r.json()["tags"] == ["Taufe Nord", "x" * 40], r.json()
            assert hole("/tags", params=ziel_seite).json() == r.json()["tags"]
            assert [e["seite"] for e in index("taufe nord")] == ["Bild_1_l"]
            # Favoriten: nur Admin, nur bekannte Dienste, doppelt zaehlt einmal
            assert sende("/favorit", {"modell": "lmstudio:x", "an": True}, mitglied).status_code == 403
            assert sende("/favorit", {"modell": "gibtsnicht:x", "an": True}).status_code == 400
            sende("/favorit", {"modell": "lmstudio:x", "an": True})
            assert sende("/favorit", {"modell": "lmstudio:x", "an": True}).json()["favoriten"] == ["lmstudio:x"]
            assert hole("/ki").json()["favoriten"] == ["lmstudio:x"]
            assert sende("/favorit", {"modell": "lmstudio:x", "an": False}).json()["favoriten"] == []
            # Gleichzeitiges: nur die Tag-Aenderung zaehlt, und eine veraltete Fassung wird nicht ueberschrieben
            jetzt = r.json()["tags"]
            assert sende("/tags", {**ziel_seite, "dazu": ["Neu"]}, mitglied).json()["tags"] == jetzt + ["Neu"]
            assert sende("/tags", {**ziel_seite, "weg": ["neu"]}, mitglied).json()["tags"] == jetzt
            f = hole("/seite", params=ziel_seite).json()["fassung"]
            assert sende("/korrektur", {**ziel_seite, "text": "Fassung A", "basis": f}, mitglied).ok
            k = sende("/korrektur", {**ziel_seite, "text": "Fassung B", "basis": f})
            assert k.status_code == 409 and k.json()["text"] == "Fassung A" and k.json()["fassung"] == f + 1, k.json()
            assert sende("/korrektur", {**ziel_seite, "text": "Fassung B", "basis": f + 1}).ok
            assert sende("/tags", {**ziel_seite, "tags": "kein Array"}).status_code == 400
            assert sende("/tags", {"buch": "../..", "seite": "x", "tags": []}).status_code == 400
            assert sende("/tagvorschlag", ziel_seite, mitglied).status_code == 403  # kostet Kontingent: nur Admin
            assert sende("/tagvorschlag", ziel_seite).json() == {"tags": ["Meyer", "Taufen"]}
            bild = hole("/mini", params=ziel_seite)
            assert bild.content.startswith(b"\xff\xd8") and "max-age" in bild.headers["Cache-Control"]
            assert mitglied.get(basis + "/index", timeout=20).ok
            assert requests.get(basis + "/index", timeout=20).status_code == 401
            assert len(hole("/seiten", params={"buch": anderes}).json()) == 11  # Tags zaehlen nicht als Seite
            # Konten bearbeiten und Passwort zuruecksetzen: nur Admin
            aendere = {"alt": "Berta", "name": "Berta B", "email": "neu@example.org", "rolle": "mitglied"}
            for pfad in ("/konto-aendern", "/zuruecksetzen"):
                assert sende(pfad, aendere, mitglied).status_code == 403, pfad
            assert sende("/konto-aendern", {**aendere, "alt": "Chef", "name": "Chef", "rolle": "mitglied"}).status_code == 400
            assert sende("/konto-aendern", {**aendere, "name": "chef"}).status_code == 400
            assert sende("/konto-aendern", aendere).ok and mitglied.get(basis + "/ich", timeout=20).json()["name"] == "Berta B"
            assert sende("/konto-aendern", {**aendere, "alt": "Berta B", "name": "Berta"}).ok
            link = sende("/zuruecksetzen", {"name": "Berta", "adresse": basis}).json()["link"]
            token = link.split("#einladung=")[1]
            assert mitglied.get(basis + "/ich", timeout=20).ok  # erst das Benutzen meldet ab
            frisch = requests.Session()
            assert sende("/einladung", {"token": token}, frisch).json() == {"name": "Berta", "reset": True}
            assert sende("/annehmen", {"token": token, "passwort": "kurz"}, frisch).status_code == 400
            assert sende("/annehmen", {"token": token, "passwort": "berta-passwort-2"}, frisch).ok
            assert mitglied.get(basis + "/ich", timeout=20).status_code == 401
            assert sende("/annehmen", {"token": token, "passwort": "berta-passwort-3"}, gast).status_code == 400
            assert sende("/anmelden", {"name": "Berta", "passwort": "berta-passwort-2"}, requests.Session()).ok
            a, b = sende("/vergessen", {"wer": "Berta"}, gast), sende("/vergessen", {"wer": "gibtsnicht"}, gast)
            assert a.ok and a.json() == b.json()  # verraet nicht, ob es das Konto gibt
            assert sende("/entfernen", {"name": "Berta"}).ok
            assert mitglied.get(basis + "/buecher", timeout=20).status_code == 401
            pruefe_hochladen(t, basis, admin, sende)
            r = hole("/datei", params={"art": "personen", "buch": anderes})
            assert r.ok and "Anna Meyer" in r.content.decode("utf-8-sig") and "attachment" in r.headers["Content-Disposition"]
            assert hole("/datei", params={"art": "pdf", "buch": anderes}).content.startswith(b"%PDF")
            assert hole("/datei", params={"art": "pdf", "buch": "../.."}).status_code == 400

            def lauf_mit(nummer, farbe):
                scan(t / "scans" / gpu_buch / f"Bild_{nummer}.jpg", falz=True, farbe=farbe)
                hole("/buecher")
                assert sende("/start", {"buecher": [gpu_buch], "gratis": True}).ok
                s = warte()
                assert s["text"] == "Fertig", s
                return modelle(gpu_buch, f"Bild_{nummer}_l")

            for nummer, farbe in ((1, 100), (2, 200), (4, 250)):
                lauf_mit(nummer, farbe)

            # lokale Dienste: Key nur beim Admin setzbar und nie ausgeliefert; ein Buch in Durchgaengen
            dienst = {"dienst": "lmstudio", "url": fake + "/v1", "key": "lm-geheim"}
            assert sende("/dienst", dienst).ok
            assert "lm-geheim" not in hole("/dienste").text and hole("/modelle", params={"dienst": "lmstudio"}).json() == ["leser-a", "leser-b"]
            lokal = {"leser1": {"dienst": "lmstudio", "modell": "leser-a"}, "leser2": {"dienst": "lmstudio", "modell": "leser-b"}}
            assert sende("/rollen", {"leser1": {"dienst": "lmstudio", "modell": ""}}).status_code == 400
            assert sende("/rollen", lokal).ok
            for i in (7, 8):
                scan(t / "scans" / gpu_buch / f"Bild_{i}.jpg", falz=True, farbe=40 * i)
            hole("/buecher")
            GEFRAGT.clear()
            assert sende("/start", {"buecher": [gpu_buch], "gratis": True}).ok and warte()["text"] == "Fertig"
            assert [m for m, _ in GEFRAGT] == ["leser-a"] * 4 + ["leser-b"] * 4, GEFRAGT  # erst alle Seiten 1x, dann 2x
            assert GEFRAGT[0][1] == "Bearer lm-geheim"
            assert modelle(gpu_buch, "Bild_7_l") == ["lmstudio:leser-a", "lmstudio:leser-b"]
            # scheitert nur der 2. Leser, bleibt die Seite mit der 1. Lesung und sagt das
            KAPUTT.add("leser-b")
            scan(t / "scans" / gpu_buch / "Bild_3.jpg", falz=True, farbe=130)
            hole("/buecher")
            assert sende("/start", {"buecher": [gpu_buch], "gratis": True}).ok and warte()["text"] == "Fertig"
            KAPUTT.clear()
            assert modelle(gpu_buch, "Bild_3_l") == ["lmstudio:leser-a"]
            assert "Nur ein Leser" in hole("/seite", params={"buch": gpu_buch, "seite": "Bild_3_l"}).json()["alt"]["warnungen"][0]
            assert sende("/rollen", {}).ok

            # 2. Leser "Automatisch": die lokalen Modelle und die Cloud werden geprueft, der beste bleibt
            gewaehlt = lambda: json.loads((t / "config" / "einstellungen.json").read_text(encoding="utf-8"))["zweitleser"][gpu_buch]
            assert lauf_mit(5, 120)[1] == "lmstudio:leser-a"  # Gleichstand: der erste kostenlose Kandidat
            assert len(gewaehlt()["kandidaten"]) == 3 and gewaehlt()["basis"] == "1. Leser", gewaehlt()
            assert sende("/korrektur", {"buch": gpu_buch, "seite": "Bild_2_l", "text": "Anna Meyer"}).ok
            assert lauf_mit(6, 220)[1] == "lmstudio:leser-a" and gewaehlt()["basis"] == "Korrekturen", gewaehlt()

            # der Mensch entscheidet: eigene Testseite, das Buch wartet, nach der Wahl kommt die 2. Lesung
            scan(t / "scans" / gpu_buch / "Bild_9.jpg", falz=True, farbe=270)
            hole("/buecher")
            wahl_ = {"buch": gpu_buch, "seiten": ["Bild_9_l"], "entscheider": "ich"}
            assert sende("/proben", {**wahl_, "seiten": ["gibtsnicht"]}).status_code == 400
            assert sende("/proben", wahl_).ok
            assert hole("/seitenwahl", params={"buch": gpu_buch}).json()["gewaehlt"] == ["Bild_9_l"]
            assert hole("/probebild", params={"buch": gpu_buch, "seite": "Bild_9_l"}).content.startswith(b"\xff\xd8")
            assert sende("/start", {"buecher": [gpu_buch], "gratis": True}).ok and warte()["text"] == "Fertig"
            assert hole("/status").json()["wartet"] == [gpu_buch] and not (t / "aus" / gpu_buch / "Bild_9_l.json").exists()
            assert gewaehlt()["offen"] and list(gewaehlt()["soll"]) == ["Bild_9_l"] and gewaehlt()["ergebnisse"][0]["texte"]["Bild_9_l"]
            assert sende("/zweitleser", {"buch": gpu_buch, "modell": "lmstudio:leser-b"}).ok and hole("/status").json()["wartet"] == []
            assert sende("/start", {"buecher": [gpu_buch], "gratis": True}).ok and warte()["text"] == "Fertig"
            assert modelle(gpu_buch, "Bild_9_l")[1] == "lmstudio:leser-b"

            # Uebersicht ohne Texte, Texte einzeln; die eigene Teilnehmerliste darf auch den 1. Leser enthalten
            kurz = next(b for b in hole("/ki").json()["buecher"] if b["buch"] == gpu_buch)
            assert "soll" not in kurz and "texte" not in kurz["ergebnisse"][0], kurz
            assert hole("/vergleich", params={"buch": gpu_buch}).json()["soll"]
            eigene = ["lmstudio:leser-a", "lmstudio:leser-b"]
            assert sende("/pruefung", {"modelle": eigene + eigene[:1]}).ok and hole("/ki").json()["teilnehmer"] == eigene
            assert sende("/pruefung", {"modelle": ["quatsch"]}).status_code == 400
            # KI-Tester: gewaehlte Seite, gewaehltes Modell; unbekannte Seiten werden abgewiesen
            probe = {"modell": "lmstudio:leser-a", "buch": gpu_buch, "seite": "Bild_9_l"}
            assert sende("/modelltest", {**probe, "seite": "../x"}).status_code == 400
            assert sende("/modelltest", probe).ok
            warte()
            x = hole("/ki").json()["tests"]["lmstudio:leser-a"]
            assert (x["buch"], x["name"], x["fehler"]) == (gpu_buch, "Bild_9_l", "") and x["text"] and x["eintraege"], x
            # Verlauf je Seite: zaehlen, vergleichen, Urteil erst ab zwei Tests
            wo = {"buch": gpu_buch, "seite": "Bild_9_l"}
            assert sende("/urteil", wo).status_code == 400
            assert sende("/modelltest", {**probe, "modell": "lmstudio:leser-b"}).ok
            warte()
            assert hole("/seitenwahl", params={"buch": gpu_buch}).json()["tests"] == {"Bild_9_l": 2}
            assert sende("/urteil", wo).ok
            warte()
            d = hole("/tests", params=wo).json()
            assert [t["modell"] for t in d["tests"]] == ["lmstudio:leser-a", "lmstudio:leser-b"], d
            assert (d["urteil"]["bester"], d["urteil"]["grund"], d["urteil"]["anzahl"]) == (1, "passt", 2), d["urteil"]

            # taeglicher Lauf: faellig setzen und den Planer arbeiten lassen
            assert sende("/plan", {"an": True, "zeit": "25:00", "buecher": [gpu_buch]}).status_code == 400
            scan(t / "scans" / gpu_buch / "Bild_3.jpg", falz=True, farbe=300)
            assert sende("/plan", {"an": True, "zeit": "00:00", "gratis": True, "buecher": [gpu_buch]}).ok
            f = t / "config" / "einstellungen.json"
            e = json.loads(f.read_text(encoding="utf-8"))
            assert e["taeglich"]["zuletzt"]  # Uhrzeit vorbei: heute nicht sofort starten
            os.environ.update(env)
            import gui
            p, jetzt = {**gui.plan(), "an": True, "zeit": "09:15", "zuletzt": ""}, time.strptime("2030-01-02 09:14", "%Y-%m-%d %H:%M")
            assert not gui.faellig(p, jetzt) and gui.faellig(p, time.strptime("2030-01-02 09:15", "%Y-%m-%d %H:%M"))
            assert not gui.faellig({**p, "zuletzt": "2030-01-02"}, time.strptime("2030-01-02 23:00", "%Y-%m-%d %H:%M"))
            e["taeglich"]["zuletzt"] = ""
            f.write_text(json.dumps(e), encoding="utf-8")
            server.terminate()
            server.wait()
            server, code = starte_server()  # Neustart: Plan und Anmeldung bleiben
            ziel = t / "aus" / gpu_buch / "Bild_3_r.json"
            for _ in range(100):
                if ziel.exists():
                    break
                time.sleep(0.2)
            assert ziel.exists(), "taeglicher Lauf ist nicht gestartet"
            time.sleep(2)

            assert hole("/ich").json()["rolle"] == "admin" and not code

            # Letzter Lauf: fertig, angehalten (bleibt so), vom Neustart unterbrochen (geht von selbst weiter)
            assert warte()["letzter"]["grund"] == "fertig"
            assert sende("/plan", {"an": False, "zeit": "00:00", "buecher": [gpu_buch]}).ok
            scan(t / "scans" / gpu_buch / "Bild_10.jpg", falz=True, farbe=310)
            assert sende("/weiterlesen", {"an": True}).ok
            assert sende("/start", {"gratis": True}).ok
            assert sende("/stopp", {}).ok
            s = hole("/status").json()
            assert not s["laeuft"] or s["text"].startswith("Wird angehalten"), s
            s = warte()
            assert s["letzter"]["grund"] == "angehalten" and s["weiterlesen"] and s["letzter"]["gratis"], s["letzter"]
            server.terminate()
            server.wait()
            ziel = t / "aus" / gpu_buch / "Bild_10_r.json"
            (ziel.parent / "roh").mkdir(exist_ok=True)
            (ziel.parent / "roh" / "Bild_10_r.0.json").write_text('{"eintr', encoding="utf-8")  # halb, wie nach Stromausfall
            e = json.loads(f.read_text(encoding="utf-8"))
            assert e["letzter_lauf"]["grund"] == "angehalten" and not gui.weiter_faellig(True, e["letzter_lauf"], 9e9)
            limit = {"grund": "limit", "zeit": 100}
            assert not gui.weiter_faellig(True, limit, 3699) and gui.weiter_faellig(True, limit, 3700)
            assert not gui.weiter_faellig(False, limit, 9e9)
            e["letzter_lauf"]["grund"] = ""  # als waere der Server mitten im Lauf ausgegangen
            f.write_text(json.dumps(e), encoding="utf-8")
            server, code = starte_server()
            for _ in range(100):
                if ziel.exists():
                    break
                time.sleep(0.2)
            assert ziel.exists(), "nach dem Neustart nicht weitergelesen"
            assert warte()["letzter"]["grund"] == "fertig"

            # Einladung per Mail: nur verschluesselt, mit dem Link im Text
            import konten
            post = []

            class Postfach:
                def __init__(self, host, port, **kw):
                    post.append((host, port))

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    pass

                def starttls(self, context):
                    post.append("tls")

                def login(self, wer, passwort):
                    post.append((wer, passwort))

                def send_message(self, m):
                    post.append((m["To"], m.get_content()))

            konten.smtplib.SMTP = Postfach
            (t / "mail").mkdir()
            konten.lade(t / "mail")
            konten.smtp_speichern({"host": "smtp.example.org", "absender": "a@example.org", "benutzer": "a", "passwort": "geheim"})
            r = konten.einladen("Carl", "c@example.org", "mitglied", basis)
            assert r["gesendet"] and post[1] == "tls" and r["link"] in post[3][1], (r, post)
            assert "geheim" not in json.dumps(konten.liste())
            post.clear()
            konten.testmail("ich@example.org")
            assert post[-1][0] == "ich@example.org" and post[1] == "tls", post
            for falsch in ("", "keine-adresse"):
                try:
                    konten.testmail(falsch)
                except ValueError:
                    continue
                raise AssertionError(falsch)
            # Passwort vergessen: Mail nur an die hinterlegte Adresse, mit der Adresse vom Admin, nicht oefter als alle 5 Minuten
            konten.annehmen(r["link"].split("=")[1], "carl-passwort-1")
            post.clear()
            konten.vergessen("C@EXAMPLE.ORG").join()
            assert post[3][0] == "c@example.org" and basis + "/#einladung=" in post[3][1], post
            assert not konten.liste()["einladungen"]  # ein Reset ist keine Einladung
            post.clear()
            konten.vergessen("Carl").join()
            konten.vergessen("gibtsnicht").join()
            assert not post, post
            konten.smtp_speichern({"host": "boese.example.org", "absender": "a@example.org"})
            assert not konten.liste()["smtp"]["passwort_gesetzt"]  # altes Passwort geht nie an einen anderen Server
            print(f"ok (paralleler Lauf: {dauer:.1f} s statt 22 s nacheinander)")
        finally:
            server.terminate()
            server.wait()


if __name__ == "__main__":
    main()
