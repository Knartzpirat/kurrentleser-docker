"""Ende-zu-Ende-Test ohne Kosten: Server wie im Container, echter PC-Helfer (aus dem Download), OmniRoute und GPU als Attrappen.

python test.py   (braucht requests und pillow)
"""
import io, json, os, subprocess, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from PIL import Image, ImageDraw

HIER = Path(__file__).parent
PASSWORT = "test-passwort-123"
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
        inhalt = {"eintraege": [{"text": "Anna Meyer", "personen": [{"name": "Anna Meyer", "rolle": "x"}]}]}
        self.antwort(200, {"choices": [{"message": {"content": json.dumps(inhalt)}}], "usage": {}})


def scan(pfad, falz, farbe):
    im = Image.new("L", (600, 400), 255)
    stift = ImageDraw.Draw(im)
    stift.text((20, farbe), "Scan", fill=0)
    if falz:
        stift.rectangle((290, 0, 305, 400), fill=60)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    im.save(pfad)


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
        env = {**os.environ, "KL_BIND": "127.0.0.1", "KL_PORT": str(port), "KL_PASSWORT": PASSWORT, "KL_PARALLEL": "3",
               "KL_DATEN": str(t / "config"), "KL_QUELLE": str(t / "scans"), "KL_AUSGABE": str(t / "aus"),
               "OMNIROUTE_URL": fake, "OMNIROUTE_API_KEY": "x"}
        server = subprocess.Popen([sys.executable, str(HIER / "app" / "gui.py")], env=env)
        basis, auth = f"http://127.0.0.1:{port}", ("egal", PASSWORT)
        hole = lambda p, **kw: requests.get(basis + p, auth=auth, timeout=20, **kw)
        sende = lambda p, d: requests.post(basis + p, json=d, auth=auth, headers={"X-KB": "1"}, timeout=20)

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
                    hole("/status")
                    break
                except requests.ConnectionError:
                    time.sleep(0.2)
            # ohne oder mit falschem Passwort gibt es nichts
            for pfad in ("/", "/status", "/buecher"):
                assert requests.get(basis + pfad, timeout=20).status_code == 401
            assert requests.get(basis + "/", auth=("a", "falsch"), timeout=20).status_code == 401
            assert requests.post(basis + "/start", json={}, headers={"X-KB": "1"}, timeout=20).status_code == 401
            assert requests.post(basis + "/start", json={}, auth=auth, timeout=20).status_code == 403  # ohne X-KB
            assert hole("/").status_code == 200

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
            assert requests.get(basis + "/helfer.zip", params={"adresse": basis}, timeout=20).status_code == 401
            assert hole("/helfer.zip", params={"adresse": 'http://x" & calc'}).status_code == 400
            assert requests.get(basis + "/helfer/ping", headers={"X-Token": "falsch"}, timeout=20).status_code == 403
            assert requests.get(basis + "/helfer/auftrag", auth=auth, timeout=20).status_code == 403
            z = zipfile.ZipFile(io.BytesIO(hole("/helfer.zip", params={"adresse": basis}).content))
            assert {"helfer.py", "lokal.py", "requirements.txt", "installieren.bat", "installieren.ps1",
                    "deinstallieren.bat", "verbindung.json"} <= set(z.namelist()), z.namelist()
            assert b"\r\n" in z.read("installieren.bat")
            z.extractall(t / "helfer")
            (t / "helfer" / "lokal.py").write_text(STUB, encoding="utf-8")

            # der heruntergeladene Helfer verbindet sich selbst und liest mit
            helfer = subprocess.Popen([sys.executable, str(t / "helfer" / "helfer.py")])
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
            sys.path.insert(0, str(HIER / "app"))
            os.environ.update(env)
            import gui
            p, jetzt = {**gui.plan(), "an": True, "zeit": "09:15", "zuletzt": ""}, time.strptime("2030-01-02 09:14", "%Y-%m-%d %H:%M")
            assert not gui.faellig(p, jetzt) and gui.faellig(p, time.strptime("2030-01-02 09:15", "%Y-%m-%d %H:%M"))
            assert not gui.faellig({**p, "zuletzt": "2030-01-02"}, time.strptime("2030-01-02 23:00", "%Y-%m-%d %H:%M"))
            e["taeglich"]["zuletzt"] = ""
            f.write_text(json.dumps(e), encoding="utf-8")
            server.terminate()
            server.wait()
            server = subprocess.Popen([sys.executable, str(HIER / "app" / "gui.py")], env=env)  # Neustart: Plan bleibt
            ziel = t / "aus" / gpu_buch / "Bild_3_r.json"
            for _ in range(100):
                if ziel.exists():
                    break
                time.sleep(0.2)
            assert ziel.exists(), "taeglicher Lauf ist nicht gestartet"
            time.sleep(2)

            # ohne Passwort darf der Server nicht ins Netz
            r = subprocess.run([sys.executable, str(HIER / "app" / "gui.py")], capture_output=True, text=True, timeout=30,
                               env={**env, "KL_BIND": "0.0.0.0", "KL_PASSWORT": "kurz", "KL_PORT": "18379"})
            assert r.returncode != 0 and "KL_PASSWORT" in r.stderr
            print(f"ok (paralleler Lauf: {dauer:.1f} s statt 22 s nacheinander)")
        finally:
            if helfer:
                helfer.terminate()
                helfer.wait()
            server.terminate()
            server.wait()


if __name__ == "__main__":
    main()
