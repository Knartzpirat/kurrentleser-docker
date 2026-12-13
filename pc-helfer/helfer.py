"""PC-Helfer: liest fuer den Kurrentleser auf dem Server als zweiter Leser auf der Grafikkarte.

Er fragt selbst beim Server nach Arbeit (verbindung.json kommt mit dem Download), nimmt also nichts von aussen an.
"""
import io, json, os, socket, sys, threading, time
from pathlib import Path

import requests
from PIL import Image

HIER = Path(__file__).parent


def lies(bild, welches):
    import lokal  # laedt torch erst bei der ersten Seite
    return lokal.lies(Image.open(io.BytesIO(bild)), welches), lokal.vram()


def main():
    if sys.stdout is None:  # pythonw im Autostart hat keine Konsole
        log = HIER / "helfer.log"
        neu = log.exists() and log.stat().st_size > 1_000_000
        sys.stdout = sys.stderr = open(log, "w" if neu else "a", encoding="utf-8", buffering=1)
    sperre = socket.socket()
    try:
        sperre.bind(("127.0.0.1", int(os.environ.get("KL_HELFER_PORT", 8378))))  # nur ein Helfer je PC
    except OSError:
        return print("Der Helfer laeuft schon.")
    v = json.loads((HIER / "verbindung.json").read_text(encoding="utf-8"))
    server, kopf = v["server"], {"X-Token": v["token"], "User-Agent": "Kurrentleser-Helfer"}

    def lebenszeichen():  # auch waehrend eine Seite gelesen wird
        while True:
            try:
                requests.get(server + "/helfer/ping", headers=kopf, timeout=10)
            except requests.RequestException:
                pass
            time.sleep(8)

    threading.Thread(target=lebenszeichen, daemon=True).start()
    print(f"Helfer verbunden mit {server}")
    while True:
        try:
            r = requests.get(server + "/helfer/auftrag", headers=kopf, timeout=40)
            if r.status_code == 204:
                continue
            if r.status_code != 200:
                raise RuntimeError(f"Server antwortet mit {r.status_code}")
            nr, welches = r.headers["X-Auftrag"], r.headers["X-Welches"]
            try:
                if welches not in ("19", "XVI"):
                    raise ValueError("unbekanntes Modell")
                zeilen, vram = lies(r.content, welches)
                ergebnis = {"zeilen": zeilen, "vram": vram}
                print(f"{time.strftime('%H:%M')} {len(zeilen)} Zeilen gelesen")
            except Exception as e:  # der Server weicht dann auf die Cloud aus
                print("Fehler beim Lesen:", e)
                ergebnis = {"fehler": str(e)}
            requests.post(server + "/helfer/ergebnis", params={"nr": nr}, json=ergebnis, headers=kopf, timeout=60)
        except Exception as e:  # Server aus oder Netz weg: spaeter wieder
            print("Keine Verbindung:", e)
            time.sleep(15)


if __name__ == "__main__":
    main()
