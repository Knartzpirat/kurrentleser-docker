"""Ende-zu-Ende-Test ohne Kosten: Server wie im Container, echter PC-Helfer (aus dem Download), OmniRoute und GPU als Attrappen.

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
STUB = """from pathlib import Path
def lies(bild, welches):
    if (Path(__file__).parent / "kaputt").exists():
        raise RuntimeError("GPU weg")
    return ["Anna Meyer"]
def vram():
    return 1
"""


class Attrappe(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, code, d):
        roh = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(1)  # so lange "denkt" das Modell
        inhalt = {"eintraege": [{"text": "Anna Meyer", "personen": [{"name": "Anna Meyer", "rolle": "x"}]}], "tags": ["Meyer", "Taufen"]}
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
    assert [w["name"] for w in rpc(s, "tools/list").json()["result"]["tools"]] == ["buecher", "suche", "seite", "scan"]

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
    helfer = None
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
            assert hole("/logo.png").content.startswith(b"\x89PNG")
            for pfad in ("/status", "/buecher", "/mitglieder", "/seite", "/helfer.zip"):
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
            for pfad in ("/mitglieder", "/helfer.zip"):
                assert mitglied.get(basis + pfad, timeout=20).status_code == 403, pfad
            for pfad in ("/start", "/neu", "/quelle", "/plan", "/reihe", "/einladen", "/entfernen", "/postausgang", "/entscheiden"):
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
            assert sum(v["n"] for v in s["verbrauch"].values()) == 22, s["verbrauch"]  # Zaehler ohne Verluste
            assert hole("/buecher").json()["buecher"][0]["fertig"] == 11
            # Warteschlange: Unbekanntes und Doppeltes faellt weg; /start ohne Auswahl liest sie
            assert sende("/reihe", {"buecher": "x"}).status_code == 400
            assert sende("/reihe", {"buecher": []}).ok and sende("/start", {"gratis": True}).status_code == 400
            assert sende("/reihe", {"buecher": [anderes, "gibtsnicht", anderes]}).ok
            assert hole("/buecher").json()["reihe"] == [anderes]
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
            assert sende("/tags", {**ziel_seite, "tags": "kein Array"}).status_code == 400
            assert sende("/tags", {"buch": "../..", "seite": "x", "tags": []}).status_code == 400
            assert sende("/tagvorschlag", ziel_seite, mitglied).status_code == 403  # kostet Kontingent: nur Admin
            assert sende("/tagvorschlag", ziel_seite).json() == {"tags": ["Meyer", "Taufen"]}
            bild = hole("/mini", params=ziel_seite)
            assert bild.content.startswith(b"\xff\xd8") and "max-age" in bild.headers["Cache-Control"]
            assert mitglied.get(basis + "/index", timeout=20).ok
            assert requests.get(basis + "/index", timeout=20).status_code == 401
            assert len(hole("/seiten", params={"buch": anderes}).json()) == 11  # Tags zaehlen nicht als Seite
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

            # ohne PC-Helfer liest die Cloud als Zweiter
            assert not hole("/status").json()["helfer"]
            assert not any(m.startswith("trocr/") for m in lauf_mit(1, 100))

            # Download: nur mit Anmeldung, nur mit sauberer Adresse, Helfer-Zugang nur mit Token
            assert hole("/helfer.zip", params={"adresse": 'http://x" & calc'}).status_code == 400
            assert requests.get(basis + "/helfer/ping", headers={"X-Token": "falsch"}, timeout=20).status_code == 403
            assert hole("/helfer/auftrag").status_code == 403
            z = zipfile.ZipFile(io.BytesIO(hole("/helfer.zip", params={"adresse": basis}).content))
            assert {"helfer.py", "lokal.py", "requirements.txt", "installieren.bat", "installieren.ps1",
                    "deinstallieren.bat", "verbindung.json"} <= set(z.namelist()), z.namelist()
            assert b"\r\n" in z.read("installieren.bat")
            z.extractall(t / "helfer")
            (t / "helfer" / "lokal.py").write_text(STUB, encoding="utf-8")

            # der heruntergeladene Helfer verbindet sich selbst und liest mit
            helfer = subprocess.Popen([sys.executable, str(t / "helfer" / "helfer.py")], env={**os.environ, "KL_HELFER_PORT": "18378"})
            for _ in range(100):
                if hole("/status").json()["helfer"]:
                    break
                time.sleep(0.2)
            assert lauf_mit(2, 200)[1] == "trocr/19"
            # Grafikkarte faellt aus: die Cloud springt ein
            (t / "helfer" / "kaputt").write_text("")
            assert not lauf_mit(4, 250)[1].startswith("trocr/")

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
            konten.smtp_speichern({"host": "boese.example.org", "absender": "a@example.org"})
            assert not konten.liste()["smtp"]["passwort_gesetzt"]  # altes Passwort geht nie an einen anderen Server
            print(f"ok (paralleler Lauf: {dauer:.1f} s statt 22 s nacheinander)")
        finally:
            if helfer:
                helfer.terminate()
                helfer.wait()
            server.terminate()
            server.wait()


if __name__ == "__main__":
    main()
