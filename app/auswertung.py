"""Auswertungen aus dem Protokoll, dem Verbrauch und deinen Korrekturen. Nur lesend; fuer die Oberflaeche und MCP."""
import difflib, json, re, statistics
from collections import Counter
from functools import lru_cache

import kb

HINWEISE = [
    "Genauigkeit gibt es nur fuer Seiten, die du korrigiert hast. Uebereinstimmung zweier KIs ist keine Genauigkeit.",
    "Unter 10 korrigierten Seiten je Modell ist ein Vergleich Zufall.",
    "Korrigiert wird ausgehend vom Text der 1. Lesung, das bevorzugt den 1. Leser etwas.",
    "Fehler und Abbrueche zaehlen erst seit es das Protokoll gibt.",
]

_aehnlich = lru_cache(maxsize=4000)(kb.aehnlich)


def protokoll():
    # shortcut: liest jedes Mal alles; ab einigen 100 000 Zeilen je Monat eine Datei anlegen
    f = kb.DATEN / "protokoll.jsonl"
    if not f.exists():
        return
    for zeile in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            yield json.loads(zeile)
        except ValueError:  # halbe Zeile nach einem Stromausfall
            pass


def _woerter(text):
    return re.findall(r"[^\W\d_]{2,}", re.sub(r"[¬=-][ \t]*\n\s*", "", text))


def _anteil(soll, ist):
    """Wie viel von dem, was im richtigen Text steht, auch gelesen wurde; die Reihenfolge ist egal."""
    return sum((Counter(soll) & Counter(ist)).values()) / len(soll) if soll else None


@lru_cache(maxsize=4000)
def _vergleich(soll, ist):
    gross = lambda t: [w for w in _woerter(t) if w[0].isupper()]
    return {"zeichen": _aehnlich(ist, soll), "namen": _anteil(gross(soll), gross(ist)),
            "zahlen": _anteil(re.findall(r"\d+", soll), re.findall(r"\d+", ist))}


def _mittel(werte):
    """Liste von _vergleich-Ergebnissen zu Mittelwerten; Seiten ohne Zahlen zaehlen bei den Zahlen nicht mit."""
    d = {"seiten_korrigiert": len(werte)}
    for k in ("zeichen", "namen", "zahlen"):
        w = [x[k] for x in werte if x[k] is not None]
        d[k] = round(sum(w) / len(w), 3) if w else None
    return d


def _korrigierte(buecher):
    """Je korrigierter Seite: (buch, name, richtiger Text, {modell: seine Lesung}, fertiger Text oder None, 1. Lesung)."""
    for buch in buecher:
        ordner = kb.AUS / buch
        for k in sorted((ordner / "korrekturen").glob("*.txt")):
            roh = [json.loads(r.read_text(encoding="utf-8")) for r in sorted(ordner.glob(f"roh/{k.stem}.*.json"))]
            fertig = ordner / f"{k.stem}.txt"
            yield (buch, k.stem, k.read_text(encoding="utf-8"), {d["modell"]: kb.klartext(d) for d in roh},
                   fertig.read_text(encoding="utf-8") if fertig.exists() else None,
                   kb.klartext(roh[0]) if roh else None)


def _verbrauch_gesamt():
    f = kb.DATEN / "verbrauch.json"
    summe = {}
    if f.exists():
        for tag in json.loads(f.read_text(encoding="utf-8")).values():
            for m, z in tag.items():
                if isinstance(z, dict):
                    s = summe.setdefault(m, Counter())
                    s.update({k: v for k, v in z.items() if isinstance(v, (int, float))})
    return summe


def statistik(buch=None):
    buecher = [buch] if buch else list(kb.BUECHER)
    anfragen, laeufe = {}, []
    for z in protokoll():
        if z.get("art") == "anfrage" and (not buch or z.get("buch") == buch):
            anfragen.setdefault(z.get("modell", ""), []).append(z)
        elif z.get("art") == "lauf_start":
            laeufe.append({"start": z["zeit"], "ergebnis": "läuft noch oder durch Neustart abgebrochen"})
        elif z.get("art") == "lauf" and laeufe:
            laeufe[-1].update(ende=z["zeit"], ergebnis=z.get("ergebnis", ""), sek=z.get("sek"))

    je_aufgabe = {}
    for z in (z for liste in anfragen.values() for z in liste):
        s = je_aufgabe.setdefault(z.get("aufgabe") or "sonst", Counter())
        s.update(anfragen=1, ein=z.get("ein") or 0, aus=z.get("aus") or 0, sek=z.get("sek") or 0)

    je_modell, je_buch, verwechselt = {}, {}, Counter()
    schieds = Counter()
    for b, _, soll, lesungen, fertig, erste in _korrigierte(buecher):
        for m, text in [*lesungen.items(), *([("Endergebnis", fertig)] if fertig is not None else [])]:
            w = _vergleich(soll, text)
            je_modell.setdefault(m, []).append(w)
            je_buch.setdefault((b, m), []).append(w)
        if fertig is None or erste is None:
            continue
        if fertig != erste:  # nur der Schiedsrichter aendert den Text der 1. Lesung
            d = _aehnlich(fertig, soll) - _aehnlich(erste, soll)
            schieds["besser" if d > .002 else "schlechter" if d < -.002 else "gleich"] += 1
        a, c = _woerter(fertig), _woerter(soll)
        for art, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, c, autojunk=False).get_opcodes():
            if art == "replace" and i2 - i1 == j2 - j1:
                verwechselt.update(zip(a[i1:i2], c[j1:j2]))

    historie = {} if buch else _verbrauch_gesamt()
    modelle = []
    for m in sorted({*anfragen, *historie, *je_modell} - {"Endergebnis"}):
        a = anfragen.get(m, [])
        gut = [z for z in a if z.get("ergebnis") == "ok"]
        zeiten = [z["sek"] for z in gut if z.get("sek") is not None]
        h = historie.get(m, {})
        n = h.get("n", 0)
        # nur ueber Antworten, die den Wert gemeldet haben; None = der Anbieter meldet ihn nicht
        gemeldet = lambda k: round(statistics.mean(w)) if (w := [z[k] for z in gut if k in z]) else None
        modelle.append({
            "modell": m, "kostenlos": kb.kostenlos(m),
            "aufgaben": sorted({z["aufgabe"] for z in a if z.get("aufgabe")}),
            "anfragen": len(a), "ok": len(gut), "erfolg": round(len(gut) / len(a), 3) if a else None,
            "fehler": dict(Counter(z.get("ergebnis") for z in a if z.get("ergebnis") != "ok")),
            "sek_je_antwort": round(statistics.median(zeiten)) if zeiten else round(h["sek"] / n) if n and h.get("sek") else None,
            "sek_laengste": round(max(zeiten)) if zeiten else None,
            "tokens_ein": round(h["ein"] / n) if n and h.get("ein") else None,
            "tokens_aus": round(h["aus"] / n) if n and h.get("aus") else None,
            **{f"tokens_{k}": gemeldet(k) for k in ("denk", "cache_gelesen", "cache_geschrieben")},
            **_mittel(je_modell.get(m, []))})

    pruefen = []
    for b in buecher:
        for f in (kb.AUS / b).glob("*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            gleich, warn = d.get("uebereinstimmung"), len(d.get("warnungen") or [])
            if "korrigiert" not in d and (warn or (gleich is not None and gleich < .9)):
                pruefen.append({"buch": b, "seite": f.stem, "uebereinstimmung": gleich, "warnungen": warn})
    pruefen.sort(key=lambda p: (p["uebereinstimmung"] if p["uebereinstimmung"] is not None else 1, -p["warnungen"]))

    return {"modelle": modelle,
            "je_aufgabe": [{"aufgabe": a, "anfragen": s["anfragen"], "ein": s["ein"], "aus": s["aus"], "sek": round(s["sek"])}
                           for a, s in sorted(je_aufgabe.items())],
            "endergebnis": _mittel(je_modell.get("Endergebnis", [])),
            "je_buch": [{"buch": b, "modell": m, **_mittel(w)} for (b, m), w in sorted(je_buch.items())],
            "schiedsrichter": {k: schieds[k] for k in ("besser", "schlechter", "gleich")},
            "verwechslungen": [{"gelesen": a, "richtig": c, "mal": n} for (a, c), n in verwechselt.most_common(20)],
            "pruefen": pruefen[:20], "pruefen_gesamt": len(pruefen),
            "laeufe": laeufe[-10:][::-1], "hinweise": HINWEISE}


def fehler(modell=None, ab=0, anzahl=50):
    """Fehlgeschlagene Anfragen, neueste zuerst."""
    alle = [z for z in protokoll() if z.get("art") == "anfrage" and z.get("ergebnis") != "ok"
            and (not modell or z.get("modell") == modell)][::-1]
    return {"gesamt": len(alle), "ab": ab, "fehler": alle[ab:ab + anzahl]}
