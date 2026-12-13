"""PC-Helfer: liest fuer den Kurrentleser auf Unraid als zweiter Leser auf der GPU. Nur fuers Heimnetz.

Start: helfer.bat. Beim ersten Start entsteht token.txt; denselben Wert bei Unraid als LOKAL_TOKEN eintragen.
"""
import hmac, io, json, os, secrets, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image

PORT = int(os.environ.get("HELFER_PORT", 8378))
MAX = 20_000_000
gpu = threading.Lock()  # immer nur eine Seite auf der Grafikkarte


def token():
    f = Path(__file__).parent / "token.txt"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(24), encoding="ascii")
    return f.read_text(encoding="ascii").strip()


def lies(bild, welches):
    import lokal  # laedt torch erst bei der ersten Seite
    with gpu:
        return lokal.lies(Image.open(io.BytesIO(bild)), welches), lokal.vram()


class Handler(BaseHTTPRequestHandler):
    def antwort(self, code, inhalt=None):
        roh = json.dumps(inhalt or {}, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def erlaubt(self):
        if hmac.compare_digest(self.headers.get("X-Token", "").encode(), token().encode()):
            return True
        self.antwort(403)
        return False

    def do_GET(self):
        if self.erlaubt():
            self.antwort(200 if self.path == "/ping" else 404)

    def do_POST(self):
        if not self.erlaubt():
            return
        u = urlparse(self.path)
        welches = parse_qs(u.query).get("welches", ["19"])[0]
        laenge = int(self.headers.get("Content-Length", 0))
        if u.path != "/lies" or welches not in ("19", "XVI") or not 0 < laenge <= MAX:
            return self.antwort(400)
        try:
            zeilen, vram = lies(self.rfile.read(laenge), welches)
        except Exception as e:  # der Container weicht dann auf die Cloud aus
            print("Fehler:", e)
            return self.antwort(500, {"fehler": str(e)})
        self.antwort(200, {"zeilen": zeilen, "vram": vram})


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    token()
    print(f"PC-Helfer auf Port {PORT}. Token steht in token.txt. Fenster offen lassen.")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
