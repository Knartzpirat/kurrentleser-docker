"""Lesequalitaet gegen von Hand geprueften Text messen.

python messen.py bestand [--referenz ORDNER]             vorhandene Ergebnisse messen (kostet nichts)
python messen.py lauf --variante V.json [--ja]           Referenzseiten neu lesen; verbraucht Anfragen, darum erst mit --ja
python messen.py selbsttest

Referenz sind die Korrekturen im Ausgabeordner, mit --referenz stattdessen <ORDNER>/<Buchordner>/<Seite>.txt.
Ein Lauf schreibt nur in einen Ordner unter --nach (Standard: messung), nie in die echten Ergebnisse.
V.json: {"optionen": {...}, "rollen": {...}}, beides wie in einstellungen.json; fehlt etwas, gilt die Einstellung.
"""
import argparse, json, re, sys, tempfile, time
import json as jsonlib
from collections import Counter
from pathlib import Path

from PIL import Image

import kb


def abstand(a, b):
    """Levenshtein: kleinste Zahl an Aenderungen, Zeichen- oder Wortfolge."""
    if len(a) < len(b):
        a, b = b, a
    zeile = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        neu = [i]
        for j, y in enumerate(b, 1):
            neu.append(min(zeile[j] + 1, neu[j - 1] + 1, zeile[j - 1] + (x != y)))
        zeile = neu
    return zeile[-1]


def glatt(text):
    return " ".join(re.sub(r"[¬=-][ \t]*\n\s*", "", text).split())


def vergleiche(soll, ist):
    """Fehlerzahlen einer Seite; gezaehlt wird, damit sich Seiten richtig zusammenfassen lassen."""
    s, i = glatt(soll), glatt(ist)
    woerter = lambda t: re.findall(r"\w+", t)
    w, v = woerter(s), woerter(i)
    treffer = lambda wahl: (sum((Counter(wahl(w)) & Counter(wahl(v))).values()), len(wahl(w)))
    wortfehler = abstand(w, v)
    namen, zahlen = (treffer(lambda l: [x for x in l if x[0].isupper()]),
                     treffer(lambda l: [x for x in l if x[0].isdigit()]))
    return {"zeichen": len(s), "zeichenfehler": abstand(s, i), "woerter": len(w), "wortfehler": wortfehler,
            "richtige_woerter": max(len(w) - wortfehler, 0), "namen_richtig": namen[0], "namen": namen[1],
            "zahlen_richtig": zahlen[0], "zahlen": zahlen[1], "unlesbar": i.count("[?]")}


def fasse(werte):
    n = Counter()
    for w in werte:
        n.update(w)
    teil = lambda a, b: round(n[a] / n[b], 4) if n[b] else None
    return {"seiten": len(werte), "CER": teil("zeichenfehler", "zeichen"), "WER": teil("wortfehler", "woerter"),
            "Namen": teil("namen_richtig", "namen"), "Zahlen": teil("zahlen_richtig", "zahlen"),
            "unlesbar": n["unlesbar"], "richtige_woerter": n["richtige_woerter"]}


def buecher():
    """Register nur lesen: ein Abgleich wuerde in den Ausgabeordner schreiben."""
    reg = json.loads((kb.AUS / "register.json").read_text(encoding="utf-8"))
    kb.INFO = {b: {"profil": e.get("profil", "kirchenbuch"), "doppelt": e.get("doppelt", {})} for b, e in reg.items()}
    return list(kb.INFO)


def referenzen(ordner=None):
    """[(buch, seite, gepruefter Text)]"""
    liste = []
    for buch in buecher():
        quelle = Path(ordner) / Path(buch).name if ordner else kb.AUS / buch / "korrekturen"
        liste += [(buch, f.stem, f.read_text(encoding="utf-8")) for f in sorted(quelle.glob("*.txt"))]
    return liste


def seiten_messen(refs, ergebnisse):
    """Je Quelle (Endergebnis und jeder Leser) die zusammengefassten Werte."""
    werte = {}
    for buch, name, soll in refs:
        ordner = ergebnisse / buch
        fertig = ordner / f"{name}.txt"
        if fertig.exists():
            werte.setdefault("Endergebnis", []).append(vergleiche(soll, fertig.read_text(encoding="utf-8")))
        for r in sorted(ordner.glob(f"roh/{name}.*.json")):
            d = json.loads(r.read_text(encoding="utf-8"))
            werte.setdefault(d.get("modell", r.name), []).append(vergleiche(soll, kb.klartext(d)))
    return {q: fasse(w) for q, w in werte.items()}


def aufwand(protokoll, richtige_woerter):
    zeilen = [json.loads(z) for z in protokoll.read_text(encoding="utf-8").splitlines()] if protokoll.exists() else []
    anfragen = [z for z in zeilen if z.get("art") == "anfrage"]
    summe = lambda k: sum(z.get(k) or 0 for z in anfragen)
    kosten = summe("kosten") if anfragen and all("kosten" in z for z in anfragen if z.get("ergebnis") == "ok") else None
    je = lambda x: round(x / richtige_woerter, 6) if richtige_woerter and x is not None else None
    return {"anfragen": len(anfragen), "fehlversuche": sum(z.get("ergebnis") != "ok" for z in anfragen),
            "tokens_ein": summe("ein"), "tokens_aus": summe("aus"), "sek": round(summe("sek")),
            "tokens_je_richtigem_wort": je(summe("ein") + summe("aus")),
            "kosten": "nicht verfuegbar" if kosten is None else kosten,
            "kosten_je_richtigem_wort": "nicht verfuegbar" if je(kosten) is None else je(kosten)}


def lauf(refs, variante, nach):
    """Die Referenzseiten mit dieser Variante neu lesen, alles in den Ordner 'nach'."""
    nach.mkdir(parents=True)  # nie in einen alten Lauf hinein: fertige Seiten wuerden uebersprungen
    kb.einst["optionen"] = {**kb.einst.get("optionen", {}), **variante.get("optionen", {})}
    kb.einst["rollen"] = {**kb.einst.get("rollen", {}), **variante.get("rollen", {})}
    kb.speichere_einst = lambda: None
    kb.DATEN = nach  # Protokoll und Verbrauch getrennt von den echten
    fehler = []
    for buch, name, _ in refs:
        stamm, kurz = name.rsplit("_", 1)
        print(f"{buch} {name}")
        try:
            neu = kb.verarbeite(kb.QUELLE / buch / f"{stamm}.jpg", ordner=nach / buch, nur=kurz)
            if not neu and not (nach / buch / f"{name}.json").exists():
                neu = [(name, "diese Seite gibt es im Scan so nicht (mehr)")]
            fehler += neu
        except (SystemExit, Exception) as e:
            fehler.append((name, str(e)))
            if isinstance(e, SystemExit):
                break
    return fehler


def selbsttest():
    assert abstand("Meyer", "Meier") == 1 and abstand(["a", "b"], ["a"]) == 1 and abstand("", "ab") == 2
    w = vergleiche("Anna Meyer 1801", "Anna Meier 1801")
    assert w["wortfehler"] == 1 and w["zeichenfehler"] == 1 and (w["namen_richtig"], w["namen"]) == (1, 2), w
    assert vergleiche("Bau¬\nmann", "Baumann")["zeichenfehler"] == 0
    assert fasse([w, w])["WER"] == round(2 / 6, 4)
    durchlauf()
    print("ok")


def durchlauf():
    """Ein ganzer Lauf mit Attrappen: zwei uneinige Leser, der Schiedsrichter sieht nur die Abweichung, dann messen."""
    soll = "Anna Meyer starb den 8 May 1801 zu Hatten"
    antwort = {"a": {"eintraege": [{"text": soll.replace("8 May", "3 May")}]},
               "b": {"eintraege": [{"text": soll.replace("Meyer", "Meier")}]},
               "s": {"entscheidungen": [{"n": 1, "richtig": "Meyer"}, {"n": 2, "richtig": "8"}]}}
    gefragt = []

    def post(url, json=None, **kw):
        gefragt.append((json["model"], next(x["text"] for x in json["messages"][0]["content"] if "text" in x)))
        d = {"choices": [{"message": {"content": jsonlib.dumps(antwort[json["model"]])}}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        return type("R", (), {"status_code": 200, "headers": {}, "json": lambda s: d, "raise_for_status": lambda s: None})()

    alt = (kb.requests.post, kb.QUELLE, kb.AUS, kb.DATEN, kb.speichere_einst, kb.INFO, dict(kb.einst))
    try:
        with tempfile.TemporaryDirectory() as t:
            kb.QUELLE, kb.AUS = Path(t) / "scans", Path(t) / "aus"
            (kb.QUELLE / "Ort/Buch").mkdir(parents=True)
            Image.new("L", (400, 600), 255).save(kb.QUELLE / "Ort/Buch/s.jpg")
            kb.requests.post, kb.INFO = post, {"Ort/Buch": {"doppelt": {"s.jpg": False}}}
            kb.einst.clear()
            kb.einst["dienste"] = {"omniroute": {"key": "attrappe"}}  # nie den echten Key aus Umgebung oder Registry
            refs = [("Ort/Buch", "s_e", soll)]
            rollen = {r: {"dienst": "omniroute", "modell": m} for r, m in
                      (("leser1", "a"), ("leser2", "b"), ("schiedsrichter", "s"))}
            nach = Path(t) / "lauf"
            # fast gleich, aber eine Zahl weicht ab: nur mit "zahlen_pruefen" wird nachgefragt
            fehler = lauf(refs, {"rollen": rollen, "optionen": {"zahlen_pruefen": True}}, nach)
            assert not fehler, fehler
            q = seiten_messen(refs, nach)
            assert [m for m, _ in gefragt] == ["a", "b", "s"] and "1. A:" in gefragt[2][1], gefragt
            assert q["Endergebnis"]["CER"] == 0 and q["omniroute:a"]["CER"] > 0, q
            auf = aufwand(nach / "protokoll.jsonl", q["Endergebnis"]["richtige_woerter"])
            assert auf["anfragen"] == 3 and auf["tokens_ein"] == 30 and auf["kosten"] == "nicht verfuegbar", auf
            assert not kb.AUS.exists()  # ein Messlauf schreibt nichts in die echten Ergebnisse
    finally:
        kb.requests.post, kb.QUELLE, kb.AUS, kb.DATEN, kb.speichere_einst, kb.INFO, einst = alt
        kb.einst.clear()
        kb.einst.update(einst)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("befehl", choices=("bestand", "lauf", "selbsttest"))
    p.add_argument("--referenz")
    p.add_argument("--variante")
    p.add_argument("--nach", default="messung")
    p.add_argument("--ja", action="store_true")
    a = p.parse_args()
    if a.befehl == "selbsttest":
        return selbsttest()
    refs = referenzen(a.referenz)
    if not refs:
        sys.exit("Keine gepruefte Seite gefunden: erst Seiten korrigieren oder --referenz angeben")
    if len(refs) < 30:
        print(f"Nur {len(refs)} gepruefte Seiten; unter 30 sagt ein Vergleich wenig.")
    if a.befehl == "bestand":
        bericht = {"qualitaet": seiten_messen(refs, kb.AUS)}
    else:
        variante = json.loads(Path(a.variante).read_text(encoding="utf-8")) if a.variante else {}
        if not a.ja:
            sys.exit(f"{len(refs)} Seiten wuerden neu gelesen (je 2 bis 3 Anfragen). Mit --ja starten.")
        nach = Path(a.nach) / f"{Path(a.variante or 'einstellung').stem}-{time.strftime('%Y%m%d-%H%M%S')}"
        fehler = lauf(refs, variante, nach)
        q = seiten_messen(refs, nach)
        bericht = {"variante": variante, "qualitaet": q,
                   "aufwand": aufwand(nach / "protokoll.jsonl", q.get("Endergebnis", {}).get("richtige_woerter", 0)),
                   "nicht_gelesen": fehler}
        (nach / "bericht.json").write_text(json.dumps(bericht, ensure_ascii=False, indent=1), encoding="utf-8")
        print("Bericht:", nach / "bericht.json")
    print(json.dumps(bericht, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
