"""Scans hochladen: Bilder einzeln oder als Ordner, Archive (ZIP, 7z, RAR) werden entpackt.

Nichts Vorhandenes wird ueberschrieben. Pfade aus Uploads und Archiven sind fremd: Python legt jede Datei selbst an.
"""
import errno, filecmp, os, re, shutil, subprocess, tarfile, tempfile, threading, time, zipfile
from pathlib import Path

from PIL import Image, ImageSequence

ZWISCHEN = ".hochladen"  # innerhalb der Quelle, damit Umbenennen ohne Kopieren geht
ARCHIVE = (".zip", ".7z", ".rar")
UMWANDELN = (".png", ".tif", ".tiff", ".bmp", ".webp")
MAX_STUECK, MAX_DATEI = 32 * 2**20, 4 * 2**30
MAX_ENTPACKT, MAX_DATEIEN = 20 * 2**30, 20000
_schloss = threading.Lock()


def _bsdtar():
    windows = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "tar.exe"
    return shutil.which("bsdtar") or (str(windows) if windows.exists() else None)


def _segmente(pfad):
    """Pfad in sichere Ordner- und Dateinamen zerlegen; None = nicht uebernehmen."""
    teile = [t.strip().rstrip(". ") if t.strip() not in (".", "..") else t.strip() for t in re.split(r"[\\/]+", pfad)]
    teile = [t for t in teile if t not in ("", ".")]
    if any(t == ".." or t.startswith(".") or t == "__MACOSX" for t in teile) or len(teile) > 8:
        return None
    return [re.sub(r'[<>:"|?*\x00-\x1f]', "_", t)[:100] for t in teile]


def stueck(quelle, kennung, offset, daten):
    """Ein Teilstueck anhaengen. Kleine Stuecke, weil Cloudflare grosse Anfragen ablehnt."""
    if not re.fullmatch(r"[0-9a-f]{32}", kennung):
        raise ValueError("ungueltiger Upload")
    ordner = quelle / ZWISCHEN
    try:
        ordner.mkdir(exist_ok=True)
        ziel = ordner / f"{kennung}.teil"
        if offset == 0:  # liegengebliebene Reste frueherer Uploads
            for alt in ordner.iterdir():
                if alt.is_file() and alt.stat().st_mtime < time.time() - 86400:
                    alt.unlink()
        da = ziel.stat().st_size if ziel.exists() else 0
        if offset != da or offset + len(daten) > MAX_DATEI:
            raise ValueError("Upload unterbrochen oder Datei ueber 4 GB")
        if shutil.disk_usage(ordner).free < len(daten) + 2**30:
            raise ValueError("auf der Freigabe ist zu wenig Platz")
        with open(ziel, "ab") as f:
            f.write(daten)
        return ziel
    except OSError as e:
        raise _lesbar(e)


def _lesbar(e):
    if e.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        return ValueError("Die Scan-Freigabe ist nur lesbar. Unraid: Container, Edit, Scans, Access Mode auf Read/Write.")
    return e


def fertig(quelle, teil, pfad, ziel):
    """Vollstaendige Datei einsortieren. pfad = Name im Upload, ziel = gewuenschter Ordner (darf leer sein)."""
    bericht = {"neu": 0, "vorhanden": 0, "uebersprungen": []}
    name, basis = _segmente(pfad), _segmente(ziel)
    try:
        if not name or basis is None:
            raise ValueError("Datei- oder Ordnername nicht erlaubt")
        endung = Path(name[-1]).suffix.lower()
        if endung in ARCHIVE:
            _entpacke(quelle, teil, endung, basis + name[:-1], Path(name[-1]).stem, bericht)
        else:
            if not basis + name[:-1]:
                raise ValueError("bitte einen Ordnernamen angeben (jedes Buch braucht seinen Ordner)")
            _lege_ab(quelle, basis + name, teil, bericht)
    except OSError as e:
        raise _lesbar(e)
    finally:
        teil.unlink(missing_ok=True)
    return bericht


def _entpacke(quelle, archiv, endung, basis, stamm, bericht):
    anzahl = menge = 0

    def eintrag(innen, strom):
        nonlocal anzahl, menge
        teile = _segmente(innen)
        if not teile:
            return bericht["uebersprungen"].append(innen)
        anzahl += 1
        if anzahl > MAX_DATEIEN:
            raise ValueError("Archiv enthaelt zu viele Dateien")
        with tempfile.NamedTemporaryFile(dir=quelle / ZWISCHEN, suffix=".teil", delete=False) as t:
            tmp = Path(t.name)
            while stueck_ := strom.read(2**20):
                menge += len(stueck_)
                if menge > MAX_ENTPACKT or shutil.disk_usage(tmp.parent).free < 2**30:
                    t.close()
                    tmp.unlink()
                    raise ValueError("Archiv ist entpackt zu gross fuer die Freigabe")
                t.write(stueck_)
        try:
            # ein Archiv ohne eigene Ordner bekommt seinen Namen als Ordner
            voll = basis + teile if basis or len(teile) > 1 else [stamm] + teile
            _lege_ab(quelle, voll, tmp, bericht)
        finally:
            tmp.unlink(missing_ok=True)

    if endung == ".zip":
        try:
            with zipfile.ZipFile(archiv) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    if info.flag_bits & 1:
                        raise ValueError("Archive mit Passwort gehen nicht")
                    with z.open(info) as strom:
                        eintrag(info.filename, strom)
        except (zipfile.BadZipFile, NotImplementedError) as e:
            raise ValueError(f"ZIP nicht lesbar: {e}")
        return

    # 7z und RAR: bsdtar wandelt in einen tar-Strom um und schreibt selbst nichts auf die Platte
    if not _bsdtar():
        raise ValueError("auf diesem Server fehlt bsdtar fuer 7z und RAR")
    with tempfile.TemporaryFile() as fehler:
        p = subprocess.Popen([_bsdtar(), "-cf", "-", "--format", "pax", "@" + str(archiv)], stdout=subprocess.PIPE,
                             stderr=fehler, env={**os.environ, "LC_ALL": "C.UTF-8"})
        try:
            with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
                for m in tar:
                    if m.isreg():  # Verknuepfungen und Geraete bleiben draussen
                        eintrag(m.name, tar.extractfile(m))
        except tarfile.TarError:
            pass  # der Grund steht in der Fehlerausgabe
        finally:
            p.stdout.close()
            p.wait()
        if p.returncode != 0 or not anzahl:
            fehler.seek(0)
            raise ValueError("Archiv nicht (vollstaendig) lesbar, vielleicht mit Passwort oder beschaedigt: "
                             + fehler.read().decode("utf-8", "replace")[-200:])


def _lege_ab(quelle, teile, datei, bericht):
    ziel = quelle.joinpath(*teile)
    if not ziel.resolve().is_relative_to(quelle.resolve()):
        return bericht["uebersprungen"].append(ziel.name)
    endung = ziel.suffix.lower()
    if endung not in (".jpg", ".jpeg", *UMWANDELN):
        return bericht["uebersprungen"].append(ziel.name)
    try:
        with Image.open(datei) as im:
            im.verify()
    except Exception:  # Pillow wirft je nach Schaden Verschiedenes, auch gegen Riesenbilder
        return bericht["uebersprungen"].append(f"{ziel.name} (kein lesbares Bild)")
    with _schloss:
        ziel.parent.mkdir(parents=True, exist_ok=True)
        if endung in (".jpg", ".jpeg"):
            return _stelle(datei, ziel.with_suffix(".jpg"), bericht)
        # Original unveraendert daneben behalten; gelesen wird die JPG-Fassung
        with Image.open(datei) as im:
            for i, bild in enumerate(ImageSequence.Iterator(im)):
                jpg = ziel.with_name(f"{ziel.stem}{'' if i == 0 else f'_{i + 1}'}.jpg")
                if not jpg.exists():
                    tmp = jpg.with_suffix(".teil")
                    bild.convert("RGB").save(tmp, "JPEG", quality=95)
                    os.replace(tmp, jpg)
                    bericht["neu"] += 1
        if not ziel.exists():
            os.replace(datei, ziel)


def _stelle(datei, ziel, bericht):
    if not ziel.exists():
        os.replace(datei, ziel)
        bericht["neu"] += 1
    elif filecmp.cmp(datei, ziel, shallow=False):
        bericht["vorhanden"] += 1
    else:
        bericht["uebersprungen"].append(f"{ziel.name} (gibt es schon mit anderem Inhalt)")
