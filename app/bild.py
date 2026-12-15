"""Bildhilfen fuer die Layout-Erkennung: der OpenCV-Import an einer Stelle und das sparsame Laden grosser Scans.

Die bestehende Bildvorbereitung (kb.haelften) bleibt bei Pillow. Fehlt OpenCV, bleibt cv2 = None: die Layout-Erkennung
meldet das und Kurrentrixx liest wie bisher.
"""
from PIL import Image

try:
    import cv2
    import numpy as np
except ImportError:  # shortcut: ohne OpenCV laeuft alles wie vor der Layout-Erkennung
    cv2 = np = None

Image.MAX_IMAGE_PIXELS = None  # eigene Scans, keine Dekompressionsbomben-Warnung; Analyse laedt ohnehin verkleinert


def verfuegbar():
    return cv2 is not None


def lade_grau(quelle, kante=1600):
    """(Graustufen-Array, Originalbreite, Originalhoehe). Lange Kante hoechstens `kante`.
    JPEG wird gleich verkleinert dekodiert (draft): ein Scan mit 48 Megapixeln braucht so wenige MB statt ~140."""
    with Image.open(quelle) as im:
        b, h = im.size
        f = kante / max(b, h)
        if f < 1:
            im.draft("L", (max(1, round(b * f)), max(1, round(h * f))))
        g = im.convert("L")
        if max(g.size) > kante:
            g.thumbnail((kante, kante), Image.LANCZOS)
    return pil_zu_cv(g), b, h


def pil_zu_cv(im):
    """Pillow -> NumPy. Graustufen bleiben 2-dimensional, Farbe wird BGR (OpenCV-Reihenfolge)."""
    if np is None:
        raise RuntimeError("OpenCV fehlt")
    a = np.asarray(im)
    if im.mode == "L":
        return a.copy()
    if im.mode != "RGB":
        a = np.asarray(im.convert("RGB"))
    return cv2.cvtColor(a, cv2.COLOR_RGB2BGR)


def cv_zu_pil(a):
    """NumPy -> Pillow; 2-dimensional = Graustufen, 3 Kanaele = BGR."""
    if a.ndim == 2:
        return Image.fromarray(a, "L")
    return Image.fromarray(cv2.cvtColor(a, cv2.COLOR_BGR2RGB), "RGB")
