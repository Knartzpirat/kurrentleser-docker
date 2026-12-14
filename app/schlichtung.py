"""Abweichungen zweier Lesungen finden und die Entscheidungen des Schiedsrichters einsetzen. Reines Python.

Der Schiedsrichter bekommt nur die strittigen Stellen und antwortet nur mit seiner Wahl; der uebrige Text bleibt
Zeichen fuer Zeichen der der 1. Lesung.
"""
import copy, difflib, re

DATUMSFELDER = ("datum", "datum_tod", "datum_begraebnis", "geburtsdatum")
FRAGE = """Zwei Lesungen dieser Seite weichen an den folgenden Stellen ab. Entscheide jede Stelle NUR anhand des Bildes.
"richtig" ist genau das, was dort steht (A, B oder deine eigene Lesung); "" wenn dort nichts davon steht.
Bist du nicht sicher, setze "unsicher": true. Nichts nach Wahrscheinlichkeit ergaenzen.
Antworte NUR mit JSON: {"entscheidungen": [{"n": 1, "richtig": "", "unsicher": false}]}
"""


def form(s):
    return re.sub(r"[\W_]+", "", s.lower())


def woerter(text):
    """[(Anfang, Ende, Vergleichsform)]; am Zeilenende getrennte Woerter zaehlen als eines."""
    liste = []
    for m in re.finditer(r"\S+", text):
        if liste and text[liste[-1][1] - 1] in "¬=-" and "\n" in text[liste[-1][1]:m.start()]:
            liste[-1] = (liste[-1][0], m.end(), liste[-1][2] + form(m.group()))
        else:
            liste.append((m.start(), m.end(), form(m.group())))
    return [w for w in liste if w[2]]


def _namen(eintrag, feld):
    werte = eintrag.get(feld) or []
    return [w for w in werte if (w.get("name") if isinstance(w, dict) else w)]


def _name(w):
    return str(w.get("name") if isinstance(w, dict) else w)


def abweichungen(a, b):
    """(Stellen, Anteil): strittige Stellen zwischen den Lesungen a und b und wie viel von a sie betreffen."""
    ea, eb = a["eintraege"], b["eintraege"]
    x = [(i, s, e, f) for i, eintrag in enumerate(ea) for s, e, f in woerter(eintrag.get("text", ""))]
    y = []
    for eintrag in eb:
        text = eintrag.get("text", "")
        y += [(text[s:e], f) for s, e, f in woerter(text)]
    ops = [o for o in difflib.SequenceMatcher(None, [w[3] for w in x], [w[1] for w in y], autojunk=False).get_opcodes()
           if o[0] != "equal"]
    # blosses Umstellen (Spalten andersherum gelesen): dieselbe Wortfolge fehlt hier und steht dort
    nur_b = {}
    for o in ops:
        if o[0] == "insert":
            nur_b.setdefault(tuple(w[1] for w in y[o[3]:o[4]]), []).append(o)
    umgestellt = []
    for o in ops:
        if o[0] == "delete":
            gegen = nur_b.get(tuple(w[3] for w in x[o[1]:o[2]]))
            if gegen:
                umgestellt += [o, gegen.pop()]
    stellen, betroffen = [], 0

    def stelle(**s):
        stellen.append({"n": len(stellen) + 1, **s})

    for o in ops:
        if o in umgestellt:
            continue
        _, i1, i2, j1, j2 = o
        betroffen += max(i2 - i1, j2 - j1)
        andere = " ".join(w[0] for w in y[j1:j2])
        if i1 == i2:  # nur B hat hier etwas: hinter das vorige Wort setzen
            i, ende = (x[i1 - 1][0], x[i1 - 1][2]) if i1 else (0, 0)
            if ea:
                stelle(eintrag=i, von=ende, bis=ende, a="", b=andere)
            continue
        for n, i in enumerate(sorted({w[0] for w in x[i1:i2]})):  # ueber Eintraege hinweg: je Eintrag eine Stelle
            teil = [w for w in x[i1:i2] if w[0] == i]
            von, bis = teil[0][1], teil[-1][2]
            stelle(eintrag=i, von=von, bis=bis, a=ea[i]["text"][von:bis], b=andere if n == 0 else "")
    if len(ea) == len(eb):  # Angaben lassen sich nur bei gleicher Einteilung zuordnen
        for i, (p, q) in enumerate(zip(ea, eb)):
            for feld in DATUMSFELDER:
                eins, zwei = p.get(feld) or "", q.get(feld) or ""
                if eins != zwei:
                    stelle(eintrag=i, feld=feld, a=eins, b=zwei)
            for feld in ("personen", "orte"):
                da = {form(_name(w)) for w in _namen(p, feld)}
                for w in _namen(q, feld):
                    if form(_name(w)) not in da:  # nur ein Leser hat diese Angabe
                        stelle(eintrag=i, feld=feld, a="", b=_name(w), wert=w)
    return stellen, betroffen / max(len(x), 1)


def hat_zahlen(stellen):
    return any(re.search(r"\d", f"{s['a']} {s['b']}") for s in stellen)


def frage(stellen, a):
    zeilen = []
    for s in stellen:
        text = a["eintraege"][s["eintrag"]].get("text", "")
        if "feld" in s:
            um, was = text[:80], f" (Angabe: {s['feld']})"
        else:
            um, was = text[max(0, s["von"] - 40):s["bis"] + 40], ""
        zeilen.append(f"{s['n']}. A: «{s['a']}»  B: «{s['b']}»{was}  Umgebung: …{' '.join(um.split())}…")
    return FRAGE + "\n".join(zeilen)


def lies(antwort):
    """JSON der Antwort zu {n: (richtig, unsicher)}."""
    import json
    d = json.loads(antwort[antwort.index("{"): antwort.rindex("}") + 1])
    wahl = {}
    for e in d["entscheidungen"]:
        if isinstance(e, dict) and isinstance(e.get("richtig"), str) and str(e.get("n", "")).isdigit():
            wahl[int(e["n"])] = (e["richtig"].strip(), bool(e.get("unsicher")))
    return {"wahl": wahl}


def anwenden(a, stellen, wahl):
    """(neue Lesung, offene Stellen). Ohne Entscheidung bleibt A, und das Wort gilt als unsicher."""
    d, offen = copy.deepcopy(a), []
    merke = lambda e, wort: wort and wort not in e.setdefault("unsicher", []) and e["unsicher"].append(wort)
    # Text von hinten nach vorn, damit die Positionen davor gueltig bleiben
    for s in sorted(stellen, key=lambda s: (s["eintrag"], s.get("von", -1)), reverse=True):
        e = d["eintraege"][s["eintrag"]]
        if s["n"] not in wahl:
            offen.append(s)
            merke(e, s["a"] or s["b"])
            continue
        richtig, unsicher = wahl[s["n"]]
        if unsicher:
            offen.append(s)
            merke(e, richtig or s["a"])
        if "feld" not in s:
            text, von, bis = e.get("text", ""), s["von"], s["bis"]
            if richtig == s["a"]:
                continue
            if von == bis:
                richtig = richtig and (" " + richtig if von else richtig + " ")
            elif not richtig:  # gestrichenes Wort: das Leerzeichen dahinter mitnehmen
                bis += text[bis:bis + 1] == " "
            e["text"] = text[:von] + richtig + text[bis:]
            alt, neu = (re.sub(r"^\W+|\W+$", "", w) for w in (s["a"], richtig))  # ohne Satzzeichen
            if " " not in alt and " " not in neu and len(alt) > 2 and neu:  # auch in Namen und Orten
                tausche = lambda t: re.sub(rf"(?<!\w){re.escape(alt)}(?!\w)", lambda _: neu, t)
                for p in e.get("personen") or []:
                    p["name"] = tausche(p.get("name", ""))
                if e.get("orte"):
                    e["orte"] = [tausche(str(o)) for o in e["orte"]]
        elif s["feld"] in DATUMSFELDER:
            if not richtig or re.fullmatch(r"\d{4}-\d\d-\d\d", richtig):
                e[s["feld"]] = richtig
        elif richtig:
            neu = {**s["wert"], "name": richtig} if isinstance(s["wert"], dict) else richtig
            e.setdefault(s["feld"], []).append(neu)
    return d, offen[::-1]
