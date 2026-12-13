"""Register im Ausgabeordner: welcher Eingangsordner gehoert zu welchem Ausgabeordner.

Der Ausgabeordner spiegelt die Ordnerstruktur der Quelle. Wird ein Eingangsordner verschoben oder umbenannt,
erkennt das Register ihn an seinen Scans (Dateiname + Groesse) und zieht die Ergebnisse mit.
Das Register liegt im Ausgabeordner und wandert mit ihm.
"""
import json, shutil, time

from PIL import Image

DATEI = "register.json"
MIN_GLEICH = 0.8  # shortcut: Anteil gleicher Scans, ab dem ein Ordner als derselbe gilt; bei mehreren Treffern wird nichts verschoben
FALZ = 15  # Helligkeitssprung in der Bildmitte; gemessen: flache Blaetter 0-10, aufgeschlagene Buecher ab 19
REGEL = 2  # hochzaehlen, wenn sich doppelseite() aendert: dann werden alle Scans neu eingestuft


def scanne(quelle):
    """{relativer Pfad: {Dateiname: Groesse}} aller Ordner unterhalb der Quelle, die .jpg enthalten."""
    ordner = {}
    for f in quelle.rglob("*.jpg"):
        if f.parent != quelle:
            ordner.setdefault(f.parent.relative_to(quelle).as_posix(), {})[f.name] = f.stat().st_size
    return ordner


def doppelseite(datei):
    """Querformat mit Falz = Doppelseite. Ohne Falz (Deckblatt, loses Blatt) bleibt der Scan ganz, damit
    zentrierter Text nicht durchgeschnitten wird. Je Scan, denn in einem Buch mischt sich beides."""
    try:
        with Image.open(datei) as im:
            if im.width <= 1.15 * im.height:
                return False
            im.draft("L", (400, 200))  # JPEG gleich klein laden
            px = im.convert("L").resize((200, 100), Image.BOX).load()
    except OSError:
        return True
    spalten = [sorted(px[x, y] for y in range(8, 92))[42] for x in range(80, 121)]  # Median: Schrift faellt heraus
    return max(spalten) - min(spalten) >= FALZ


def versioniere(ordner, stamm, grund):
    """Fertige Halbseiten eines Scans beiseitelegen (nichts loeschen). Bei eigenen Korrekturen bleibt alles liegen."""
    namen = [f"{stamm}_l", f"{stamm}_r"]
    if any((ordner / "korrekturen" / f"{n}.txt").exists() for n in namen):
        return False
    for name in namen:
        for f in [*ordner.glob(f"{name}.*"), *ordner.glob(f"roh/{name}.*"), *ordner.glob(f"neu/{name}.*")]:
            ziel = ordner / "versionen" / name / f"{time.strftime('%Y%m%d-%H%M%S')}-{grund}" / f.relative_to(ordner)
            ziel.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(f, ziel)
    return True


def ganz_lesen(aus, buch, datei):
    """Notfall: Text laeuft ueber den Schnitt. Den Scan ab jetzt als ganze Doppelseite auswerten."""
    if not versioniere(aus / buch, datei.rsplit(".", 1)[0], "geschnitten"):
        return False
    reg = json.loads((aus / DATEI).read_text(encoding="utf-8"))
    reg[buch]["doppelt"][datei] = False
    (aus / DATEI).write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def gleich(alt, neu):
    return sum(neu.get(n) == g for n, g in alt.items()) / max(len(alt), 1)


def aufraeumen(ordner, wurzel):
    """Leere Elternordner nach einem Umzug entfernen."""
    while ordner != wurzel and ordner.is_dir() and not any(ordner.iterdir()):
        ordner.rmdir()
        ordner = ordner.parent


def abgleich(quelle, aus):
    """Gibt (Buecher, Hinweise, Ereignisse) zurueck. Buecher = relative Pfade; Hinweise bleiben, bis das Problem behoben ist."""
    datei = aus / DATEI
    reg = json.loads(datei.read_text(encoding="utf-8")) if datei.exists() else {}
    jetzt, hinweise, ereignisse = scanne(quelle), [], []
    frei = [p for p in jetzt if p not in reg]
    for alt in [p for p in reg if p not in jetzt]:
        treffer = [p for p in frei if gleich(reg[alt]["scans"], jetzt[p]) >= MIN_GLEICH]
        if len(treffer) != 1:
            if (aus / alt).exists():
                hinweise.append(f"Eingangsordner nicht gefunden: {alt}. Die Ergebnisse bleiben erhalten.")
            else:
                del reg[alt]  # nichts zu schuetzen
            continue
        neu = treffer[0]
        if (aus / alt).exists():
            if (aus / neu).exists():
                hinweise.append(f"{alt} sieht verschoben aus nach {neu}, aber dort gibt es schon Ergebnisse. Nichts verschoben.")
                continue
            (aus / neu).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(aus / alt, aus / neu)
            aufraeumen((aus / alt).parent, aus)
        reg[neu] = reg.pop(alt)
        frei.remove(neu)
        ereignisse.append(f"Verschoben erkannt: {alt} -> {neu}. Ergebnisse sind mitgezogen.")
    for pfad, scans in jetzt.items():
        e = reg.setdefault(pfad, {})
        e["scans"] = scans
        e.setdefault("profil", "kirchenbuch")  # shortcut: Standard fuer neue Buecher, in der Oberflaeche umstellbar
        alt = e["doppelt"] if isinstance(e.get("doppelt"), dict) else {}
        veraltet = e.get("regel") != REGEL
        e["doppelt"] = {n: alt[n] if n in alt and not veraltet else doppelseite(quelle / pfad / n) for n in scans}
        for n in scans:  # bisher geteilt, jetzt ganz: die zerschnittenen Ergebnisse weichen
            if veraltet and alt.get(n) and not e["doppelt"][n] and not versioniere(aus / pfad, n.rsplit(".", 1)[0], "geschnitten"):
                e["doppelt"][n] = True
        e["regel"] = REGEL
    aus.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return {p: {k: reg[p][k] for k in ("profil", "doppelt")} for p in sorted(jetzt)}, hinweise, ereignisse


def profil_setzen(aus, buecher, profil):
    datei = aus / DATEI
    reg = json.loads(datei.read_text(encoding="utf-8"))
    for b in buecher:
        reg[b]["profil"] = profil
    datei.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")


def selbsttest():
    import tempfile
    from pathlib import Path
    from PIL import ImageDraw
    with tempfile.TemporaryDirectory() as t:
        blatt = Image.new("L", (600, 400), 255)
        stift = ImageDraw.Draw(blatt)
        for y in range(60, 340, 40):
            stift.line((200, y, 400, y), fill=0, width=6)  # zentrierter Text
        blatt.save(Path(t, "blatt.jpg"))
        stift.rectangle((290, 0, 305, 400), fill=60)  # Falz
        blatt.save(Path(t, "buch.jpg"))
        assert not doppelseite(Path(t, "blatt.jpg")) and doppelseite(Path(t, "buch.jpg"))
        h = Path(t, "h")
        (h / "roh").mkdir(parents=True)
        (h / "Bild_1_l.json").write_text("{}")
        (h / "roh" / "Bild_1_l.0.json").write_text("{}")
        assert versioniere(h, "Bild_1", "test") and not list(h.glob("Bild_1_l.*")) and len(list(h.rglob("*.json"))) == 2
        q, a = Path(t, "Q"), Path(t, "Q (ausgewertet)")
        for n in "ab":
            (q / "Ort" / "Buch1").mkdir(parents=True, exist_ok=True)
            (q / "Ort" / "Buch1" / f"Bild_{n}.jpg").write_bytes(n.encode() * 10)
        assert list(abgleich(q, a)[0]) == ["Ort/Buch1"]
        (a / "Ort" / "Buch1").mkdir(parents=True)
        (a / "Ort" / "Buch1" / "Bild_a_l.json").write_text("{}")
        (q / "Ort").rename(q / "Neu")  # Eltern umbenannt
        buecher, hinweise, ereignisse = abgleich(q, a)
        assert list(buecher) == ["Neu/Buch1"] and not hinweise and len(ereignisse) == 1, (buecher, hinweise, ereignisse)
        assert (a / "Neu" / "Buch1" / "Bild_a_l.json").exists() and not (a / "Ort").exists()
        shutil.rmtree(q / "Neu")  # Eingang weg: Ergebnisse bleiben, Hinweis erscheint
        assert abgleich(q, a)[1] and (a / "Neu" / "Buch1").exists()


if __name__ == "__main__":
    selbsttest()
    print("ok")
