"""Layout-Erkennung: einspaltig oder zweispaltig, Einzelseite oder Doppelseite, Ueberschrift, Randnotizen.

Reines Bildverfahren (OpenCV), ohne KI und ohne Netz. Die Datei ist nirgends im Lesepfad eingehaengt: sie liest einen Scan
und liefert eine Beschreibung. Das Original bleibt unveraendert, alle Koordinaten sind auf das ganze Bild bezogen und
normiert (0 bis 1). Unsichere Seiten bekommen eine niedrige Konfidenz und den Typ "unklar" statt einer Vermutung.

    python layout_detector.py <Scan oder Ordner> [--bilder <Ausgabeordner>] [--json]
"""
import json, os, sys, time
from pathlib import Path

import bild

cv2, np = bild.cv2, bild.np

VERSION = 1  # hochzaehlen, wenn sich das Verfahren aendert: gespeicherte Ergebnisse gelten dann als veraltet
KANTE = 1600  # Analysegroesse (lange Kante); reicht fuer Spalten, die Schrift selbst wird nicht gelesen
LUECKE_MIN = 0.008  # schmalste Spaltengasse, Anteil der Seitenbreite
PROM_MIN = 0.22  # so deutlich muss sich die Gasse von der Umgebung abheben (0 = gar nicht, 1 = ueberall ganz leer)
SPALTE_MIN = 0.20  # schmalste Hauptspalte, Anteil der Textbreite; schmaleres am Rand = Randnotiz
RAND_MAX = 0.25  # breiteste Randnotiz
TABELLE_MAX = 0.3  # ist der schmalere von zwei Bloecken schmaler als dieser Anteil, ist es eine Tabelle
TYPEN = ("einspaltig_einzel", "zweispaltig_einzel", "einspaltig_doppel", "zweispaltig_doppel", "unregelmaessig", "leer", "unklar")


# ---- Pruefung von Koordinaten (gilt spaeter auch fuer Antworten einer KI) ----
def pruefe_spalten(spalten, min_breite=0.05, toleranz=0.01):
    """spalten: [{"x1": .., "x2": ..}] normiert. Gibt (bereinigte Liste, Probleme) zurueck; bei Problemen None statt Liste.
    Abgelehnt werden: keine Zahlen, ausserhalb 0..1 (mehr als die Toleranz), zu schmal, verkehrt herum, ueberlappend."""
    probleme, liste = [], []
    if not isinstance(spalten, (list, tuple)) or not spalten:
        return None, ["keine Spalten"]
    for i, s in enumerate(spalten, 1):
        try:
            x1, x2 = float(s["x1"]), float(s["x2"])
        except (KeyError, TypeError, ValueError):
            probleme.append(f"Spalte {i}: keine Zahlen")
            continue
        if not (x1 == x1 and x2 == x2):  # NaN
            probleme.append(f"Spalte {i}: keine Zahl")
            continue
        if x1 < -toleranz or x2 > 1 + toleranz:
            probleme.append(f"Spalte {i}: ausserhalb des Bildes")
        x1, x2 = max(0.0, x1), min(1.0, x2)
        if x2 - x1 < min_breite:
            probleme.append(f"Spalte {i}: zu schmal")
        liste.append({**s, "x1": round(x1, 4), "x2": round(x2, 4)})
    liste.sort(key=lambda s: s["x1"])
    for a, b in zip(liste, liste[1:]):
        if b["x1"] < a["x2"] - 1e-9:
            probleme.append("Spalten ueberlappen")
    return (None, probleme) if probleme else (liste, [])


def pruefe_layout(d):
    """Plausibilitaet einer ganzen Beschreibung (auch einer von aussen gelieferten). Gibt die Liste der Probleme zurueck."""
    if not isinstance(d, dict) or d.get("typ") not in TYPEN:
        return ["unbekannter Typ"]
    probleme = []
    k = d.get("konfidenz")
    if not isinstance(k, (int, float)) or not 0 <= k <= 1:
        probleme.append("Konfidenz ausserhalb 0..1")
    for s in d.get("seiten") or []:
        if s.get("spalten"):
            probleme += pruefe_spalten(s["spalten"])[1]
        for r in s.get("randnotizen") or []:
            if not 0 <= r.get("x1", -1) < r.get("x2", -1) <= 1:
                probleme.append("Randnotiz ausserhalb des Bildes")
    return probleme


# ---- Bausteine ----
def glaetten(v, n):
    n = max(1, int(n))
    return np.convolve(v.astype(np.float32), np.ones(n, np.float32) / n, mode="same")


def textmaske(g):
    """1 = Tinte. Lokale Schwelle: Wasserzeichen und Papiertoenung fallen heraus, grosse Flaechen (Raender, Finger,
    Linien) und kleinste Koerner ebenfalls."""
    h, b = g.shape
    block = max(15, (b // 30) | 1)
    g = cv2.GaussianBlur(g, (0, 0), max(0.8, b / 1600))  # Kornrauschen daempfen, bevor die Schwelle greift
    m = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, 12)
    hell = cv2.GaussianBlur(g, (0, 0), b / 60)
    m[hell < 75] = 0  # schwarzer Scanhintergrund, Einband, Tisch
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    ok = (st[:, cv2.CC_STAT_AREA] >= 8) & (st[:, cv2.CC_STAT_HEIGHT] <= 0.05 * h) & (st[:, cv2.CC_STAT_WIDTH] <= 0.15 * b)
    ok[0] = False
    return ok[lab].astype(np.uint8)


def schraeglage(teil):
    """Neigung der Zeilen in Grad (positiv = gegen den Uhrzeigersinn gedreht); 0 bei Unklarheit."""
    h, b = teil.shape
    f = min(1.0, 500 / max(b, 1))
    klein = cv2.resize(teil.astype(np.float32), (max(1, int(b * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
    mitte = (klein.shape[1] / 2, klein.shape[0] / 2)

    def wert(grad):
        r = cv2.warpAffine(klein, cv2.getRotationMatrix2D(mitte, grad, 1), (klein.shape[1], klein.shape[0]))
        return float(np.var(r.sum(1)))
    grobe = {w: wert(w) for w in np.arange(-4, 4.01, 0.5)}
    beste = max(grobe, key=grobe.get)
    fein = {w: wert(w) for w in np.arange(beste - 0.4, beste + 0.41, 0.1)}
    beste = max(fein, key=fein.get)
    if fein[beste] < 1.03 * wert(0.0):  # kaum besser als gerade: keine Aussage
        return 0.0
    return round(float(beste), 2)


def entdrehe(teil, grad):
    if abs(grad) < 0.3:
        return teil
    h, b = teil.shape
    return cv2.warpAffine(teil, cv2.getRotationMatrix2D((b / 2, h / 2), grad, 1), (b, h))


def finde_falz(maske, g):
    """Buchfalz einer Doppelseite: die tiefste Senke der Tintendichte im mittleren Bereich. Gibt ((Anfang, Ende) in Pixeln
    oder None) und den Helligkeitssprung in der Mitte zurueck (wie register.doppelseite, nur als Zusatzhinweis)."""
    h, b = maske.shape
    prof = glaetten(maske.sum(0), max(3, b // 100))
    von, bis = int(b * .36), int(b * .64)
    x = von + int(np.argmin(prof[von:bis]))
    flanken = np.concatenate([prof[max(0, x - int(.14 * b)):max(0, x - int(.02 * b))], prof[x + int(.02 * b):x + int(.14 * b)]])
    beste = None
    if flanken.size and float(np.median(flanken)) > 0:
        flanke = float(np.median(flanken))
        if prof[x] <= 0.4 * flanke:
            a = c = x
            while a > 0 and prof[a - 1] <= 0.5 * flanke:
                a -= 1
            while c < b - 1 and prof[c + 1] <= 0.5 * flanke:
                c += 1
            a, c = min(a, x - 3), max(c + 1, x + 3)
            gesamt = float(maske.sum()) or 1.0
            if maske[:, :a].sum() >= 0.05 * gesamt and maske[:, c:].sum() >= 0.05 * gesamt:
                beste = (a, c)
    zeilen = g[int(.08 * h):int(.92 * h), int(.4 * b):int(.6 * b)]
    spalten = np.median(zeilen, axis=0) if zeilen.size else np.zeros(1)
    return beste, float(spalten.max() - spalten.min())


def luecken_kurve(koerper):
    """Fuer jede Spaltenlage: in welchem Anteil der Zeilenstreifen ist dort kein Strich? (1 = ueberall leer).
    Dichte Handschrift hat keine ganz leere Gasse; die Gasse zwischen Spalten zeigt sich dann nur als flacher Gipfel."""
    kh, kb = koerper.shape
    n = max(10, min(60, kh // 12))
    sw = max(3, kb // 300)
    streifen = []
    for i in range(n):
        z = koerper[kh * i // n:kh * (i + 1) // n]
        if z.sum() > 0.02 * z.size:
            streifen.append(glaetten(z.sum(0), sw) <= 0.3)
    return (np.mean(streifen, axis=0), len(streifen)) if len(streifen) >= 3 else (None, len(streifen))


def gipfel(kurve, von, bis, glatt):
    """Staerkster Gipfel der Kurve zwischen von und bis: (Lage, Prominenz, Hoehe, Anfang, Ende, Grundwert). Prominenz = Hoehe ueber dem
    Mittelwert der Kurve; Anfang/Ende dort, wo der Gipfel auf die Haelfte seiner Prominenz gefallen ist."""
    s = glaetten(kurve, glatt)
    basis = float(np.median(s[int(.1 * len(s)):int(.9 * len(s))]))
    von, bis = int(von), int(bis)
    fenster = s[von:bis]
    idx = np.where(fenster >= fenster.max() - 0.02)[0]
    laeufe = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
    i = von + int(np.median(max(laeufe, key=len)))  # auf einem Plateau dessen Mitte (bei mehreren das breiteste)
    if i - von < 2 or bis - 1 - i < 2:  # Gipfel liegt auf dem Rand des Suchbereichs: der eigentliche Gipfel waere draussen
        return i, 0.0, float(s[i]), i, i + 1, basis
    halb = basis + 0.5 * (s[i] - basis)
    a, c = i, i
    while a > 0 and s[a - 1] >= halb:
        a -= 1
    while c < len(s) - 1 and s[c + 1] >= halb:
        c += 1
    return i, float(s[i] - basis), float(s[i]), a, c + 1, basis


def schwelle(basis, n):
    """Mindest-Prominenz einer Gasse: fest, und mehr als der Zufall bei n Zeilenstreifen hergibt (3 Standardabweichungen)."""
    return max(PROM_MIN, 3 * (max(basis * (1 - basis), 0.01) / max(n, 1)) ** 0.5)


def spaltengrenzen(kurve, n, von, bis, tb, mind, tiefe=0):
    """Alle Gassen zwischen Hauptspalten im Bereich von..bis (nur das Innere, nie am Rand): [(Anfang, Ende, Prominenz)]."""
    if bis - von < 2 * SPALTE_MIN * tb or tiefe > 1:
        return []
    breit = bis - von
    i, prom, hoehe, a, c, basis = gipfel(kurve, von + 0.25 * breit, von + 0.75 * breit, max(3, tb // 150))
    if prom < max(schwelle(basis, n), 0.35 if tiefe else 0) or hoehe < (0.6 if tiefe else 0.35) or not mind <= c - a <= 0.2 * tb:
        return []
    return spaltengrenzen(kurve, n, von, a, tb, mind, tiefe + 1) + [(a, c, prom)] + spaltengrenzen(kurve, n, c, bis, tb, mind, tiefe + 1)


def zeilenbaender(zeilen, schwelle):
    """[(von, bis)] zusammenhaengender Zeilenhoehen."""
    an = zeilen > schwelle
    baender, x = [], 0
    while x < len(an):
        if an[x]:
            y = x
            while y < len(an) and an[y]:
                y += 1
            baender.append((x, y))
            x = y
        else:
            x += 1
    return baender


def ueberschrift(teil, y0, y1, spalten_luecke):
    """Kopfbereich einer Seite als (von, bis) in Zeilen oder None.
    Zweispaltig: die oberen Zeilen, in denen Tinte in der Spaltenluecke steht. Sonst: ein abgesetzter erster Block."""
    hoehe = y1 - y0
    if hoehe < 40:
        return None
    zeilen = glaetten(teil[y0:y1].sum(1), max(3, hoehe // 150))
    pos = zeilen[zeilen > 0]
    if not pos.size:
        return None
    if spalten_luecke:
        a, b = spalten_luecke
        quer = glaetten(teil[y0:y1, a:b].sum(1), max(3, hoehe // 150))
        oben = [i for i in range(int(hoehe * .3)) if quer[i] > 0.5]
        return (y0, y0 + max(oben) + 1) if oben else None
    baender = zeilenbaender(zeilen, 0.15 * float(np.median(pos)))
    if len(baender) < 4:
        return None
    erste = [baender[0]]
    abstaende = [b[0] - a[1] for a, b in zip(baender, baender[1:])]
    med = float(np.median(abstaende)) or 1.0
    for a, b in zip(baender, baender[1:]):  # eng liegende Zeilen gehoeren zum selben Block
        if b[0] - a[1] > 1.5 * med:
            break
        erste.append(b)
    if len(erste) == len(baender):
        return None
    ende = erste[-1][1]
    absatz = baender[len(erste)][0] - ende
    if ende <= 0.15 * hoehe and absatz >= 2 * med:
        return (y0, y0 + ende)
    return None


def hauptbereich(spalten, g_teil, zs, seite_b):
    """(Anfang, Ende) der Schrift einer Seite. Schmale Randstreifen zaehlen nicht dazu, wenn sie dunkel sind (Buchruecken,
    Einband, Tisch) oder kaum Tinte tragen (Hintergrund mit Wasserzeichen, Flecken)."""
    dicht = spalten > zs
    ta, te = int(np.argmax(dicht)), int(len(dicht) - np.argmax(dicht[::-1]))
    hell = glaetten(g_teil.mean(0), max(3, seite_b // 200))
    gesamt = float(spalten.sum()) or 1.0
    for _ in range(3):
        idx = np.where(dicht[ta:te])[0]
        bruch = np.where(np.diff(idx) > 0.02 * seite_b)[0] if idx.size > 1 else []
        if not len(bruch):
            break
        links = (ta + idx[0], ta + idx[bruch[0]] + 1, (ta + idx[bruch[0] + 1], te))
        rechts = (ta + idx[bruch[-1] + 1], ta + idx[-1] + 1, (ta, ta + idx[bruch[-1]] + 1))
        gekuerzt = False
        for k0, k1, rest in (links, rechts):
            breite = k1 - k0
            dunkel = breite < 0.12 * (te - ta) and hell[k0:k1].mean() < 0.8 * float(np.percentile(hell[rest[0]:rest[1]], 90))
            kaum = breite < 0.4 * (te - ta) and float(spalten[k0:k1].sum()) < 0.03 * gesamt
            if dunkel or kaum:
                ta, te = rest
                gekuerzt = True
                break
        if not gekuerzt:
            break
    return ta, te


def seite_analysieren(maske, g, x0, x1, name, h, b):
    """Eine Seite (Spaltenbereich x0..x1). Gibt ein Dict mit Spalten, Ueberschrift, Randnotizen, Konfidenz zurueck."""
    flaeche = (x1 - x0) * h
    s = {"name": name, "kasten": [round(x0 / b, 4), 0.0, round(x1 / b, 4), 1.0], "spalten": [], "randnotizen": [],
         "ueberschrift": None, "text": None, "schraeg_grad": 0.0, "konfidenz": 0.0, "grund": []}
    teil = maske[:, x0:x1]
    tinte = int(teil.sum())
    if tinte < 0.0005 * flaeche:
        s["typ"] = "leer"
        s["konfidenz"] = 0.9
        s["grund"].append("kaum Schrift")
        return s
    grad = schraeglage(teil)
    s["schraeg_grad"] = grad
    teil = entdrehe(teil, grad)
    zeilen = glaetten(teil.sum(1), max(3, h // 200))
    spalten = glaetten(teil.sum(0), max(3, (x1 - x0) // 200))
    ya, xa = zeilen[zeilen > 0], spalten[spalten > 0]
    zr, zs = 0.08 * float(np.percentile(ya, 90)), 0.08 * float(np.percentile(xa, 90))
    zl = np.where(zeilen > zr)[0]
    y0, y1 = int(zl[0]), int(zl[-1]) + 1
    ta, te = hauptbereich(spalten, g[:, x0:x1], zs, x1 - x0)
    tb = te - ta
    s["text"] = [round((x0 + ta) / b, 4), round(y0 / h, 4), round((x0 + te) / b, 4), round(y1 / h, 4)]
    if tb < 0.2 * (x1 - x0) or y1 - y0 < 0.05 * h:
        s["typ"], s["konfidenz"] = "unklar", 0.3
        s["grund"].append("Textbereich zu klein")
        return s
    koerper = teil[y0:y1, ta:te]
    kurve, n_streifen = luecken_kurve(koerper)
    if kurve is None:
        s["typ"], s["konfidenz"] = "unklar", 0.4
        s["grund"].append("zu wenig Zeilen fuer eine Aussage")
        return s
    mind = max(LUECKE_MIN * (x1 - x0), 4)
    grenzen = spaltengrenzen(kurve, n_streifen, 0, tb, tb, mind)
    glatt = max(3, tb // 150)
    # Randnotizen: kleiner Block am Rand, durch eine deutliche Gasse getrennt, nicht dunkler als die Seite (sonst Einband)
    rand, hell = [], glaetten(g[y0:y1, x0 + ta:x0 + te].mean(0), glatt)
    for w, von, bis in (("links", 0.03 * tb, 0.4 * tb), ("rechts", 0.6 * tb, 0.97 * tb)):
        i, prom, hoehe, a, c, _ = gipfel(kurve, von, bis, glatt)
        if prom < 0.35 or hoehe < 0.6 or c - a < mind:
            continue
        block = (0, a) if w == "links" else (c, tb)
        if not 0.05 * tb <= block[1] - block[0] <= RAND_MAX * tb or koerper[:, block[0]:block[1]].sum() < 0.04 * koerper.sum():
            continue
        if hell[block[0]:block[1]].mean() < 0.8 * float(np.percentile(hell, 90)):
            continue
        rand.append((w, block, (a, c)))
    kanten = [0] + [v for gr in grenzen for v in gr[:2]] + [tb]
    spaltenliste = [(kanten[i], kanten[i + 1]) for i in range(0, len(kanten), 2)]
    for w, block, gasse in rand:
        if w == "links" and spaltenliste[0][0] == 0 and spaltenliste[0][1] - gasse[1] >= SPALTE_MIN * tb:
            spaltenliste[0] = (gasse[1], spaltenliste[0][1])
        elif w == "rechts" and spaltenliste[-1][1] == tb and gasse[0] - spaltenliste[-1][0] >= SPALTE_MIN * tb:
            spaltenliste[-1] = (spaltenliste[-1][0], gasse[0])
        else:
            rand = [r for r in rand if r[0] != w]  # liegt zwischen den Hauptspalten: keine Randnotiz
    luecke_mitte = None
    if len(spaltenliste) == 2 and grenzen:
        luecke_mitte = (ta + grenzen[0][0], ta + grenzen[0][1])
    s["spalten"] = [{"x1": round((x0 + ta + a) / b, 4), "x2": round((x0 + ta + c) / b, 4)} for a, c in spaltenliste]
    s["randnotizen"] = [{"seite": w, "x1": round((x0 + ta + bl[0]) / b, 4), "x2": round((x0 + ta + bl[1]) / b, 4)} for w, bl, _ in rand]
    k = ueberschrift(teil, y0, y1, luecke_mitte)
    if k:
        s["ueberschrift"] = {"y1": round(k[0] / h, 4), "y2": round(k[1] / h, 4), "ueber_spalten": bool(luecke_mitte)}
    n = len(spaltenliste)
    s["typ"] = {1: "einspaltig", 2: "zweispaltig"}.get(n, "unregelmaessig")
    if n == 1:
        # Gipfel knapp unter der Schwelle: die Aussage "eine Spalte" ist dann unsicher
        _, stark, _, _, _, basis = gipfel(kurve, 0.25 * tb, 0.75 * tb, glatt)
        grenze = schwelle(basis, n_streifen)
        s["gasse_prom"] = round(stark, 2)
        s["konfidenz"] = 0.9 if stark < 0.6 * grenze else 0.7 if stark < 0.85 * grenze else 0.45
        if stark >= 0.85 * grenze:
            s["grund"].append("moegliche Spaltengasse, aber nicht eindeutig")
    elif n == 2 and min(c - a for a, c in spaltenliste) < TABELLE_MAX * sum(c - a for a, c in spaltenliste):
        # ein schmaler Block neben einem breiten (Nr., Datum | Eintrag): Registertabelle, keine zwei Lesespalten.
        # Getrennt gelesen wuerde Datum und Eintrag auseinanderreissen, also nicht schneiden.
        s["typ"], s["konfidenz"] = "unregelmaessig", 0.6
        s["grund"].append("schmaler Block neben breiter Spalte: Tabelle, nicht trennen")
    elif n == 2:
        prom = grenzen[0][2]
        links_t, rechts_t = float(koerper[:, :grenzen[0][0]].sum()) or 1.0, float(koerper[:, grenzen[0][1]:].sum()) or 1.0
        gleich = min(links_t, rechts_t) / max(links_t, rechts_t)
        s["konfidenz"] = round(min(0.95, 0.5 + 0.35 * min((prom - PROM_MIN) / 0.4, 1) + 0.1 * min(gleich / 0.5, 1)), 2)
        if gleich < 0.25:
            s["grund"].append("sehr ungleiche Spalten")
    else:
        s["konfidenz"] = 0.5
        s["grund"].append(f"{n} Spalten: Tabelle oder unregelmaessiges Register")
    if abs(grad) >= 0.3:
        s["grund"].append(f"Schraeglage {grad} Grad (nur fuer die Analyse ausgeglichen)")
    return s


def erkenne(quelle, kante=KANTE):
    """Beschreibung eines Scans. Wirft nie: Fehler und fehlendes OpenCV ergeben den Typ "unklar" mit Begruendung."""
    t0 = time.time()
    leer = {"version": VERSION, "typ": "unklar", "konfidenz": 0.0, "grund": [], "seiten": [], "falz": None, "merkmale": [], "bild": {}}
    if not bild.verfuegbar():
        leer["grund"].append("OpenCV ist nicht installiert")
        return leer
    try:
        d = _erkenne(quelle, kante)
    except (OSError, ValueError, cv2.error) as e:
        leer["grund"].append(f"Bild nicht auswertbar: {type(e).__name__}")
        return leer
    d["sek"] = round(time.time() - t0, 2)
    return d


def _erkenne(quelle, kante):
    g, ob, oh = bild.lade_grau(quelle, kante)
    h, b = g.shape
    p5, p95 = np.percentile(g, (1, 99))
    d = {"version": VERSION, "typ": "unklar", "konfidenz": 0.0, "grund": [], "falz": None, "merkmale": [],
         "bild": {"breite": ob, "hoehe": oh, "verhaeltnis": round(ob / oh, 3), "helligkeit": round(float(g.mean()), 1),
                  "kontrast": round(float(p95 - p5), 1), "schaerfe": round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 1),
                  "analyse": [b, h]}}
    maske = textmaske(g)
    doppelt, falz_h = False, 0.0
    bereiche = [("e", 0, b)]
    if ob > 1.15 * oh:
        falz, falz_h = finde_falz(maske, g)
        if falz:
            doppelt = True
            bereiche = [("l", 0, falz[0]), ("r", falz[1], b)]
            d["falz"] = {"x": round((falz[0] + falz[1]) / 2 / b, 4), "breite": round((falz[1] - falz[0]) / b, 4)}
        elif falz_h >= 15:  # Helligkeitssprung, aber keine freie Luecke: Text laeuft dicht an den Falz
            d["grund"].append("Falz nur an der Helligkeit erkannt, Luecke zwischen den Seiten nicht sauber")
        else:
            d["grund"].append("Querformat ohne erkennbaren Falz: als eine Seite behandelt")
    d["seiten"] = [seite_analysieren(maske, g, x0, x1, n, h, b) for n, x0, x1 in bereiche]
    seiten = d["seiten"]
    if all(s["typ"] == "leer" for s in seiten):
        d["typ"], d["konfidenz"] = "leer", min(s["konfidenz"] for s in seiten)
        return d
    ns = [len(s["spalten"]) for s in seiten if s["typ"] != "leer"]
    if any(s["typ"] == "unklar" for s in seiten):
        d["typ"] = "unklar"
    elif any(n > 2 for n in ns) or len(set(ns)) > 1 or any(s["typ"] == "unregelmaessig" for s in seiten):
        d["typ"] = "unregelmaessig"
    else:
        d["typ"] = ("zweispaltig" if ns[0] == 2 else "einspaltig") + ("_doppel" if doppelt else "_einzel")
    k = min(s["konfidenz"] for s in seiten if s["typ"] != "leer")
    if d["bild"]["kontrast"] < 60:
        k *= 0.8
        d["grund"].append("geringer Kontrast")
    if doppelt and not d["falz"]:
        k *= 0.8
    d["konfidenz"] = round(k, 2)
    if d["typ"] == "unklar" or k < 0.5:
        d["typ"] = "unklar" if d["typ"] != "unregelmaessig" else d["typ"]
    if any(s.get("ueberschrift") for s in seiten):
        d["merkmale"].append("ueberschrift")
    if any(s.get("randnotizen") for s in seiten):
        d["merkmale"].append("randnotizen")
    for s in seiten:
        d["grund"] += [f"{s['name']}: {t}" for t in s.pop("grund")]
        s.pop("typ", None)
    return d


# ---- Selbsttest mit gezeichneten Seiten (keine echten Scans noetig) ----
def _blatt(b, h, spalten, zeilen=(0.08, 0.92), kopf=None, rand=None, grad=0.0, rauschen=4.0, falz=None, seed=1):
    """Gezeichnete Seite: Zeilen aus Wortstrichen in den Spalten (Anteile der Breite), optional Kopfzeile ueber alles,
    Randnotiz, Falz (dunkle Linie), Wasserzeichen, Rauschen und Schraeglage."""
    import random
    from PIL import Image, ImageDraw
    zufall = random.Random(seed)
    im = Image.new("L", (b, h), 235)
    st = ImageDraw.Draw(im)
    for k in range(-h, b, 160):  # helles diagonales Wasserzeichen
        st.line((k, h, k + h, 0), fill=222, width=14)

    def zeile(x1, x2, y):
        x = x1
        while x < x2 - 20:
            w = zufall.randint(24, 70)
            e = min(x + w, x2)
            st.line((x, y + zufall.randint(-2, 2), e, y + zufall.randint(-2, 2)), fill=45, width=3)
            st.line((x + 4, y - 9, x + 7, y + 6), fill=50, width=2)
            x = e + zufall.randint(12, 20)
        if x < x2 - 6:  # Blocksatz: die Zeile endet am Rand
            st.line((x, y, x2 - zufall.randint(0, 6), y), fill=45, width=3)
    y = int(h * zeilen[0])
    if kopf:
        while y < h * kopf:
            zeile(int(b * min(s[0] for s in spalten)), int(b * max(s[1] for s in spalten)), y)
            y += 34
        y += 40
    while y < h * zeilen[1]:
        for x1, x2 in spalten:
            zeile(int(b * x1), int(b * x2), y)
        if rand and (y // 34) % 5:
            zeile(int(b * rand[0]), int(b * rand[1]), y)
        y += 34
    if falz:
        st.rectangle((int(b * falz) - 3, 0, int(b * falz) + 3, h), fill=90)
    a = np.asarray(im, np.float32) + np.random.default_rng(seed).normal(0, rauschen, (h, b))
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "L")
    return im.rotate(grad, fillcolor=235, resample=Image.BICUBIC) if grad else im


def selbsttest():
    import tempfile
    # Pruefung von Koordinaten
    assert pruefe_spalten([{"x1": .1, "x2": .45}, {"x1": .55, "x2": .9}])[0]
    assert pruefe_spalten([{"x1": .1, "x2": .6}, {"x1": .5, "x2": .9}])[0] is None  # ueberlappen
    assert pruefe_spalten([{"x1": .1, "x2": 1.4}])[0] is None and pruefe_spalten([{"x1": .5, "x2": .52}])[0] is None
    assert pruefe_spalten([{"x1": "a", "x2": 1}])[0] is None and pruefe_spalten([{"x1": float("nan"), "x2": .5}])[0] is None
    assert pruefe_spalten([])[0] is None and pruefe_spalten("x")[0] is None and pruefe_spalten([{"x1": .1}])[0] is None
    assert pruefe_layout({"typ": "quatsch"}) and pruefe_layout({"typ": "leer", "konfidenz": 2}) and not pruefe_layout({"typ": "leer", "konfidenz": .5})
    # ohne OpenCV: kein Absturz, ehrliche Antwort
    gemerkt, bild.cv2 = bild.cv2, None
    try:
        assert erkenne("gibt-es-nicht.jpg")["typ"] == "unklar"
    finally:
        bild.cv2 = gemerkt
    if not bild.verfuegbar():
        print("OpenCV fehlt: nur die Pruefungen ohne Bild gelaufen")
        return
    with tempfile.TemporaryDirectory() as t:
        def pruefe(name, im, typ, spalten=None, falz=None, **merkmale):
            pfad = Path(t, name + ".jpg")
            im.save(pfad, quality=90)
            d = erkenne(pfad)
            assert d["typ"] == typ, (name, d["typ"], d["konfidenz"], d["grund"])
            assert not pruefe_layout(d), (name, pruefe_layout(d))
            if falz is not None:
                assert d["falz"] and abs(d["falz"]["x"] - falz) < 0.03, (name, d["falz"])
            for i, s in enumerate(spalten or []):  # Spalten je Seite: [(x1, x2), ...]
                for c, (x1, x2) in zip(d["seiten"][i]["spalten"], s):
                    assert abs(c["x1"] - x1) < 0.04 and abs(c["x2"] - x2) < 0.04, (name, d["seiten"][i]["spalten"], s)
                assert len(d["seiten"][i]["spalten"]) == len(s), (name, d["seiten"][i]["spalten"])
            for m, soll in merkmale.items():
                assert (m in d["merkmale"]) == soll, (name, m, d["merkmale"])
            return d
        pruefe("ein", _blatt(900, 1200, [(.12, .88)]), "einspaltig_einzel", [[(.12, .88)]])
        pruefe("zwei", _blatt(900, 1200, [(.10, .47), (.53, .90)]), "zweispaltig_einzel", [[(.10, .47), (.53, .90)]])
        pruefe("zwei_ungleich", _blatt(900, 1200, [(.10, .60), (.66, .90)]), "zweispaltig_einzel", [[(.10, .60), (.66, .90)]])
        pruefe("doppel1", _blatt(1800, 1200, [(.06, .46), (.54, .94)], falz=.5), "einspaltig_doppel", [[(.06, .46)], [(.54, .94)]], falz=.5)
        pruefe("doppel2", _blatt(1800, 1200, [(.04, .24), (.28, .48), (.56, .74), (.78, .96)], falz=.52), "zweispaltig_doppel",
               [[(.04, .24), (.28, .48)], [(.56, .74), (.78, .96)]], falz=.52)
        pruefe("kopf", _blatt(900, 1200, [(.10, .47), (.53, .90)], kopf=.16), "zweispaltig_einzel", ueberschrift=True)
        pruefe("ohne_kopf", _blatt(900, 1200, [(.10, .47), (.53, .90)]), "zweispaltig_einzel", ueberschrift=False)
        d = pruefe("rand", _blatt(900, 1200, [(.12, .74)], rand=(.84, .95)), "einspaltig_einzel", randnotizen=True)
        assert d["seiten"][0]["randnotizen"][0]["seite"] == "rechts" and d["seiten"][0]["spalten"][0]["x2"] < .80, d["seiten"][0]
        pruefe("schief", _blatt(900, 1200, [(.10, .47), (.53, .90)], grad=2.0), "zweispaltig_einzel")
        pruefe("leer", _blatt(900, 1200, [], zeilen=(0.5, 0.4)), "leer")
        pruefe("tabelle", _blatt(900, 1200, [(.08, .22), (.32, .92)]), "unregelmaessig")  # schmaler Block neben breitem
        pruefe("drei", _blatt(900, 1200, [(.06, .30), (.36, .62), (.68, .94)]), "unregelmaessig")
        # schlechte Qualitaet: richtig oder "unklar", aber nie sicher falsch
        d = erkenne(_speichere(_blatt(900, 1200, [(.10, .47), (.53, .90)], rauschen=30), Path(t, "rauschen.jpg")))
        assert d["typ"] in ("zweispaltig_einzel", "unklar"), d
        # kaputte und fehlende Dateien
        Path(t, "kaputt.jpg").write_bytes(b"kein Bild")
        assert erkenne(Path(t, "kaputt.jpg"))["typ"] == "unklar" and erkenne(Path(t, "fehlt.jpg"))["typ"] == "unklar"
        # grosses Format wird verkleinert geladen
        gross = _blatt(900, 1200, [(.12, .88)]).resize((6000, 8000))
        assert erkenne(_speichere(gross, Path(t, "gross.jpg")))["typ"] == "einspaltig_einzel"


def _speichere(im, pfad):
    im.save(pfad, quality=85)
    return pfad



# ---- Anzeige und Kommandozeile ----
def zeichne(quelle, d, ziel):
    """Kontrollbild: Falz, Seiten, Spalten (gruen), Randnotizen (blau), Ueberschrift (rot)."""
    g, _, _ = bild.lade_grau(quelle, KANTE)
    h, b = g.shape
    f = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    if d.get("falz"):
        x = int(d["falz"]["x"] * b)
        cv2.line(f, (x, 0), (x, h), (0, 165, 255), 3)
    for s in d["seiten"]:
        for c in s["spalten"]:
            cv2.rectangle(f, (int(c["x1"] * b), int((s["text"] or [0, 0, 0, 1])[1] * h)),
                          (int(c["x2"] * b), int((s["text"] or [0, 0, 0, 1])[3] * h)), (0, 200, 0), 3)
        for r in s["randnotizen"]:
            cv2.rectangle(f, (int(r["x1"] * b), 0), (int(r["x2"] * b), h - 1), (255, 0, 0), 3)
        if s["ueberschrift"]:
            cv2.rectangle(f, (int(s["spalten"][0]["x1"] * b) if s["spalten"] else 0, int(s["ueberschrift"]["y1"] * h)),
                          (int(s["spalten"][-1]["x2"] * b) if s["spalten"] else b, int(s["ueberschrift"]["y2"] * h)), (0, 0, 255), 3)
    cv2.putText(f, f"{d['typ']} {d['konfidenz']}", (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)
    bild.cv_zu_pil(f).save(ziel, "JPEG", quality=80)


def kurz(d):
    sp = " | ".join(",".join(f"{c['x1']:.2f}-{c['x2']:.2f}" for c in s["spalten"]) or "-" for s in d["seiten"])
    falz = f"{d['falz']['x']:.2f}" if d.get("falz") else "-"
    return f"{d['typ']:<20} {d['konfidenz']:<5} falz {falz:<5} spalten {sp}  {','.join(d['merkmale'])}"


def main(argv):
    if argv == ["selbsttest"]:
        selbsttest()
        return print("ok")
    ziel, bilder, als_json = None, None, "--json" in argv
    args = [a for a in argv if a != "--json"]
    if "--bilder" in args:
        i = args.index("--bilder")
        bilder = Path(args[i + 1])
        bilder.mkdir(parents=True, exist_ok=True)
        del args[i:i + 2]
    if not args:
        sys.exit(__doc__)
    ziel = Path(args[0])
    dateien = sorted(ziel.glob("*.jpg")) if ziel.is_dir() else [ziel]
    import resource
    for f in dateien:
        d = erkenne(f)
        if als_json:
            print(json.dumps({f.name: d}, ensure_ascii=False))
        else:
            print(f"{f.name:<16} {kurz(d)}  {d.get('sek', '')}s")
        if bilder and d["seiten"]:
            zeichne(f, d, bilder / (f.stem + ".jpg"))
    print(f"Spitzen-Arbeitsspeicher: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
