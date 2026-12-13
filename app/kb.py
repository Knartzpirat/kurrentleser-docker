"""Kirchenbuch-Pipeline: zwei Leser, Schiedsrichter, Plausibilitaet, PDF. Fassung fuer den Docker-Container.

python kb.py test            je 2 Seiten aus jedem Buch
python kb.py lauf [TEIL]     alle Seiten (TEIL = Teil des Buchordners, z.B. 1801)
python kb.py bewerten        Modelle gegen deine Korrekturen messen
python kb.py selbsttest
Fertige Schritte werden uebersprungen: nach Abbruch einfach neu starten.
"""
import base64, csv, difflib, importlib.util, io, json, os, re, shutil, sys, textwrap, threading, time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

import register

HIER = Path(__file__).parent
DATEN = Path(os.environ.get("KL_DATEN", HIER))  # Einstellungen und Verbrauch, im Container /config
EINST = DATEN / "einstellungen.json"  # {"quelle": "...", "ausgabe": "...", "omniroute": "http://...", "taeglich": {...}}
# Im Container sind die Ordner fest eingehaengt; sie lassen sich dann nicht ueber die Oberflaeche verstellen.
FEST = bool(os.environ.get("KL_QUELLE"))
_sperre = threading.Lock()  # Verbrauch und Register bei mehreren Seiten gleichzeitig
einst = json.loads(EINST.read_text(encoding="utf-8")) if EINST.exists() else {}
BUECHER, INFO, HINWEISE, EREIGNISSE = [], {}, [], []  # Buecher = Ordner mit Scans, relativ zur Quelle (z.B. "Ort/Ort - Beerdigte 1801-1859")


def ordner_setzen():
    """Der Ausgabeordner spiegelt die Struktur der Quelle; Standard: neben der Quelle, "<Quelle> (ausgewertet)"."""
    global QUELLE, AUS
    quelle, ausgabe = (os.environ.get("KL_QUELLE"), os.environ.get("KL_AUSGABE")) if FEST else (einst.get("quelle"), einst.get("ausgabe"))
    QUELLE = Path(quelle or HIER / "scans")
    AUS = Path(ausgabe) if ausgabe else QUELLE.with_name(QUELLE.name + " (ausgewertet)")


ordner_setzen()


def speichere_einst():
    EINST.write_text(json.dumps(einst, ensure_ascii=False, indent=1), encoding="utf-8")


def ordner_aendern(quelle="", ausgabe=""):
    """Ordner uebernehmen und festhalten. Ein vorhandener Ausgabeordner zieht samt Register an den neuen Ort um."""
    if FEST:
        raise ValueError("Die Ordner sind im Container fest eingestellt")
    q = Path(quelle) if quelle else QUELLE
    if not q.is_dir():
        raise ValueError("Quellordner nicht gefunden")
    neu = Path(ausgabe) if ausgabe else AUS if einst.get("ausgabe") else q.with_name(q.name + " (ausgewertet)")
    if neu != AUS and AUS.is_dir() and not (neu / register.DATEI).exists() and not (neu.is_dir() and any(neu.iterdir())):
        if neu.is_dir():
            neu.rmdir()
        neu.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(AUS, neu)
    einst.update(quelle=str(q), ausgabe=str(neu))
    speichere_einst()
    ordner_setzen()
    abgleichen()


def abgleichen():
    """Quelle einlesen und das Register nachfuehren; verschobene Eingangsordner ziehen ihre Ergebnisse mit."""
    global BUECHER, INFO, HINWEISE
    BUECHER, INFO, HINWEISE = [], {}, []
    if not QUELLE.is_dir():
        HINWEISE.append(f"Quellordner nicht gefunden: {QUELLE}. Unter 'Ordner' den neuen Ort angeben.")
    elif einst.get("gesehen") == str(AUS) and not (AUS / register.DATEI).exists():
        HINWEISE.append(f"Ausgabeordner nicht gefunden: {AUS}. Wurde er verschoben? Unter 'Ordner' den neuen Ort angeben, "
                        "sonst wird alles noch einmal gelesen.")
    else:
        INFO, HINWEISE, neu = register.abgleich(QUELLE, AUS)
        BUECHER = list(INFO)
        EREIGNISSE.extend(neu)
        if einst.get("gesehen") != str(AUS):
            einst["gesehen"] = str(AUS)
            speichere_einst()
    return BUECHER


def teile(buch, scan):
    """'lr' fuer eine Doppelseite, 'e' fuer eine einzelne Seite (Deckblatt, Einzelblatt)."""
    return "lr" if INFO.get(buch, {}).get("doppelt", {}).get(scan, True) else "e"


def profil_setzen(buecher, profil):
    if profil not in PROMPTS or not all(b in INFO for b in buecher):
        raise ValueError("unbekanntes Profil oder Buch")
    register.profil_setzen(AUS, buecher, profil)
    abgleichen()
    EREIGNISSE.append(f"Profil {profil} gesetzt. Schon gelesene Seiten bleiben, wie sie sind.")


def korrektur(buch, name):
    return AUS / buch / "korrekturen" / f"{name}.txt"


OMNI = os.environ.get("OMNIROUTE_URL") or einst.get("omniroute", "http://localhost:20128/v1")
LOKAL_URL = os.environ.get("LOKAL_URL", "").rstrip("/")  # GPU-Helfer auf dem PC, z.B. http://PC-IP:8378

# Erster Leser = Ergebnis. Eigener Google-Schluessel; Gratisstufe nur 20 Anfragen/Tag. Flash Lite erfindet zu viel.
# Google zaehlt das Gratislimit je Modell (ca. 20/Tag): ist eines leer, kommt das naechste dran.
GRATIS = ["gemini/gemini-3.8-flash", "gemini/gemini-3.7-flash", "gemini/gemini-4-hydrogen",
          "gemini/gemini-3-flash-preview"]
GRATIS_LIMIT = 20  # ca. Anfragen je Modell und Tag
_leer = set()
# Ist das Gratiskontingent leer (und "Nur kostenlos" aus): erst das im GitHub-Copilot-Abo enthaltene Kontingent,
# zuletzt das Claude-Abo. Alle vier am 13.12. an einer echten Seite geprueft bzw. bisher in Betrieb.
ABO = ["github/gemini-3.8-flash", "github/gemini-4-hydrogen", "github/claude-sonnet-5.5", "cc/claude-sonnet-5-5"]
ZWEITLESER = ABO[2:]  # andere Modellfamilie als der erste Leser, damit sie nicht dieselben Fehler machen
LESER = [GRATIS[0], ZWEITLESER[0]]
SCHIEDSRICHTER = "cc/claude-opus-5-5"
# 19. Jh.: zweiter Leser ist TrOCR Kurrent auf der GPU (lokal.py). Aeltere Schrift liest es zu schlecht.
GPU_ZWEITLESER = ("1801-1859", "1860-1885", "Ehestiftungen")
SCHWELLE = 0.92  # darunter entscheidet der Schiedsrichter

SEITE_DOPPELT = "Das Bild zeigt die {seite} Seite einer Doppelseite. Ignoriere angeschnittenen Text der Nachbarseite und das Wasserzeichen."
SEITE_EINZELN = ("Das Bild zeigt den ganzen Scan: eine einzelne Seite oder eine Doppelseite. Lies alles, bei zwei Seiten erst die "
                 "linke, dann die rechte. Zeilen, die ueber die Mitte laufen, gehoeren zusammen. Ignoriere ein Wasserzeichen.")

PROMPT = """Du transkribierst ein deutsches Kirchenbuch, Buch: {buch}.
{seitentext}
Lies buchstabengetreu (alte Schreibweise beibehalten, nichts modernisieren, nichts erfinden).
Unlesbares als [?], unsicher gelesene Woerter zusaetzlich in "unsicher".
Woerter oder Zeilen DIESER Seite, die am Bildrand abgeschnitten sind, traegst du in "angeschnitten" ein (nicht den Text der Nachbarseite).
Antworte NUR mit JSON:
{{"ueberschrift": "", "angeschnitten": [], "eintraege": [{{"nr": "", "art": "Taufe|Trauung|Tod|Ehestiftung|Register|Sonstiges",
"datum": "JJJJ-MM-TT", "datum_tod": "", "datum_begraebnis": "", "geburtsdatum": "",
"alter": {{"jahre": null, "monate": null, "tage": null}},
"personen": [{{"name": "", "rolle": ""}}], "orte": [], "text": "vollstaendiger Wortlaut", "unsicher": []}}]}}
Unbekannte Felder leer lassen."""

FREITEXT = """Du transkribierst ein historisches Dokument, Titel: {buch}.
{seitentext}
Schrift und Sprache sind nicht bekannt (Kurrent, Suetterlin, lateinische Handschrift oder Druck): erkenne sie selbst.
Lies buchstabengetreu (alte Schreibweise beibehalten, nichts modernisieren, nichts erfinden).
Unlesbares als [?], unsicher gelesene Woerter zusaetzlich in "unsicher".
Gib jeden Absatz, Eintrag oder Tabellenzeile als eigenen Eintrag in Lesereihenfolge wieder.
Woerter oder Zeilen DIESER Seite, die am Bildrand abgeschnitten sind, traegst du in "angeschnitten" ein (nicht den Text der Nachbarseite).
Antworte NUR mit JSON:
{{"ueberschrift": "", "angeschnitten": [], "eintraege": [{{"nr": "", "text": "vollstaendiger Wortlaut", "unsicher": []}}]}}
Unbekannte Felder leer lassen."""
PROMPTS = {"kirchenbuch": PROMPT, "freitext": FREITEXT}


nur_gratis = False  # True: nur Gratismodelle und GPU, kein Abo, kein Schiedsrichter
melde = lambda **kw: None  # die GUI haengt hier ihre Fortschrittsanzeige ein


def verbrauch(modell=None, **mess):
    """Nutzung dieses Werkzeugs je Modell und Google-Tag (Wechsel 9 Uhr deutscher Zeit): n Antworten, ein/aus Tokens,
    sek Rechenzeit, vram = GPU-Speicherspitze in MB. Aeltere Staende ohne Details (nur eine Zahl) werden uebernommen."""
    with _sperre:
        f = DATEN / "verbrauch.json"
        alle = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        heute = str((datetime.now(timezone.utc) - timedelta(hours=8)).date())
        tag = {m: v if isinstance(v, dict) else {"n": v} for m, v in alle.get(heute, {}).items()}
        if modell:
            z = tag.setdefault(modell, {})
            z["n"] = z.get("n", 0) + 1
            for k, v in mess.items():
                z[k] = max(z.get(k, 0), v) if k == "vram" else round(z.get(k, 0) + v, 1)
            alle[heute] = tag
            f.write_text(json.dumps(alle, indent=1), encoding="utf-8")
        return tag


def api_key():
    k = os.environ.get("OMNIROUTE_API_KEY")
    if not k and os.name == "nt":  # frisch gesetzte Benutzervariable ohne Neustart
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as h:
                k = winreg.QueryValueEx(h, "OMNIROUTE_API_KEY")[0]
        except OSError:
            pass
    if not k:
        sys.exit("OMNIROUTE_API_KEY fehlt, siehe ANLEITUNG.md")
    return k


def parse(antwort):
    d = json.loads(antwort[antwort.index("{"): antwort.rindex("}") + 1])
    if not isinstance(d.get("eintraege"), list):
        raise ValueError("kein 'eintraege' im JSON")
    return d


class SeiteUnlesbar(Exception):
    """Ein Modell liefert fuer diese Seite nichts Brauchbares (z.B. Antwort abgeschnitten). Dasselbe noch einmal zu fragen hilft nicht."""


def frage(modell, prompt, bild, ohne=()):
    """Gratis- und Abo-Modelle sind Ketten: ist eines am Limit, kommt das naechste, Kostenloses immer zuerst."""
    if modell in GRATIS:
        kette = GRATIS + ([] if nur_gratis else ABO)
    elif modell in ZWEITLESER:
        kette = ZWEITLESER
    else:
        return frage_eins(modell, prompt, bild)
    gescheitert = []
    for m in kette:
        if m not in _leer and m not in ohne:
            try:
                d = frage_eins(m, prompt, bild, kontingent=True)
            except SeiteUnlesbar as e:  # nur diese Seite, das Modell bleibt im Rennen
                print(f"    {e}, naechstes Modell")
                gescheitert.append(str(e))
                continue
            if d is not None:
                return {**d, "modell": m}
            _leer.add(m)
            print(f"    {m}: Limit erreicht, naechstes Modell")
    if gescheitert:
        raise SeiteUnlesbar("; ".join(gescheitert))
    sys.exit("Alle Gratismodelle am Limit. Morgen neu starten oder ohne Haken bei 'Nur kostenlos'. Fertiges bleibt erhalten."
             if nur_gratis else "Alle Modelle am Limit. Spaeter neu starten, Fertiges bleibt erhalten.")


def frage_eins(modell, prompt, bild, kontingent=False):
    """Gibt bei kontingent=True None zurueck, wenn das Modell zweimal mit 402/429/503 antwortet."""
    voll = 0
    if modell.startswith("trocr/"):
        t0 = time.time()
        if LOKAL_URL:
            r = requests.post(f"{LOKAL_URL}/lies?welches={modell[6:]}", data=bild, timeout=900,
                              headers={"X-Token": os.environ.get("LOKAL_TOKEN", "")})
            r.raise_for_status()
            zeilen, vram = r.json()["zeilen"], r.json()["vram"]
        else:
            import lokal  # braucht die GPU-Pakete
            zeilen, vram = lokal.lies(Image.open(io.BytesIO(bild)), modell[6:]), lokal.vram()
        verbrauch(modell, sek=time.time() - t0, vram=vram)
        return {"eintraege": [{"text": "\n".join(zeilen)}]}
    url, name, kopf = OMNI, modell, {"Authorization": "Bearer " + api_key()}
    body = {"model": name, "stream": False, "max_tokens": 16000, "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(bild).decode()}}]}]}
    for versuch in range(5):
        try:
            t0 = time.time()
            r = requests.post(url + "/chat/completions", json=body, headers=kopf, timeout=900)
            if r.status_code in (401, 403):
                sys.exit(f"{modell}: Zugriff verweigert ({r.status_code}), Key pruefen")
            if kontingent and r.status_code in (402, 429, 503):
                voll += 1
                if voll == 2:
                    return None
                time.sleep(65)  # koennte nur das Minutenlimit sein
                continue
            r.raise_for_status()
            u = r.json().get("usage") or {}  # nicht jeder Anbieter meldet Tokens
            verbrauch(modell, ein=u.get("prompt_tokens", 0), aus=u.get("completion_tokens", 0), sek=time.time() - t0)
            wahl = r.json()["choices"][0]
            if wahl.get("finish_reason") == "length":
                raise SeiteUnlesbar(f"{modell}: Antwort abgeschnitten")
            return parse(wahl["message"]["content"])
        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"    {modell} Versuch {versuch + 1}: {e}")
            time.sleep(15 * 2 ** versuch)
    sys.exit(f"{modell} antwortet nicht (Kontingent leer?). Spaeter neu starten, Fertiges bleibt erhalten.")


def gpu_da():
    """Ist der GPU-Leser gerade erreichbar? Sonst liest sofort ein Cloud-Modell als Zweiter."""
    if not LOKAL_URL:
        return bool(importlib.util.find_spec("torch") and importlib.util.find_spec("lokal"))
    try:
        return requests.get(LOKAL_URL + "/ping", headers={"X-Token": os.environ.get("LOKAL_TOKEN", "")}, timeout=3).ok
    except requests.RequestException:
        return False


def haelften(pfad, teile="lr"):
    # shortcut: fester Schnitt mit Ueberlappung; ob ueberhaupt geschnitten wird, entscheidet register.doppelseite.
    im = Image.open(pfad).convert("RGB")
    b, h = im.size
    if teile == "e":
        kaesten = (("e", "", (0, 0, b, h)),)
    else:
        kaesten = (("l", "linke", (0, 0, int(b * .57), h)), ("r", "rechte", (int(b * .43), 0, b, h)))
    for kurz, name, kasten in kaesten:
        t = im.crop(kasten)
        g = 3400 if kurz == "e" and b > h else 2400  # ganze Doppelseite: genug Aufloesung je Seite
        t.thumbnail((g, g))
        puffer = io.BytesIO()
        t.save(puffer, "JPEG", quality=88)
        yield kurz, name, puffer.getvalue()


def klartext(d):
    return "\n\n".join(f"{e.get('nr', '')} {e.get('text', '')}".strip() for e in d["eintraege"])


def aehnlich(a, b):
    n = lambda s: " ".join(re.sub(r"[¬=-][ \t]*\n", "", s).lower().split())
    return difflib.SequenceMatcher(None, n(a), n(b), autojunk=False).ratio()


def unbestaetigt(text, lokal_text):
    """Woerter (ab 4 Buchstaben) aus text, die der GPU-Leser nicht aehnlich gelesen hat."""
    w = lambda s: re.findall(r"[^\W\d_]{4,}", re.sub(r"[¬=-][ \t]*\n", "", s))
    andere = [x.lower() for x in w(lokal_text)]
    return [x for x in w(text) if not difflib.get_close_matches(x.lower(), andere, 1, 0.75)], len(w(text))


def tag(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def pruefe(eintraege, buch):
    """Plausibilitaet; gibt Liste von Warnungen zurueck."""
    warn, letzte = [], None
    jahre = [int(j) for j in re.findall(r"\b1[6-9]\d\d\b|\b20\d\d\b", buch)]
    for i, e in enumerate(eintraege, 1):
        wer = f"Eintrag {e.get('nr') or i}"
        tod, grab, geb = (tag(e.get(k)) for k in ("datum_tod", "datum_begraebnis", "geburtsdatum"))
        if tod and grab and not timedelta(0) <= grab - tod <= timedelta(21):
            warn.append(f"{wer}: Begraebnis {grab} passt nicht zum Tod {tod}")
        alt = (e.get("alter") or {}).get("jahre")
        if tod and geb and isinstance(alt, int):
            soll = tod.year - geb.year - ((tod.month, tod.day) < (geb.month, geb.day))
            if soll != alt:
                warn.append(f"{wer}: Alter {alt}, aus Daten waeren es {soll}")
        for d in (tod, grab, tag(e.get("datum"))):
            if d and jahre and not min(jahre) - 1 <= d.year <= max(jahre) + 1:
                warn.append(f"{wer}: Jahr {d.year} ausserhalb des Buchs")
                break
        nr = str(e.get("nr", "")).strip(" .")
        if nr.isdigit():
            if letzte is not None and int(nr) != letzte + 1:
                warn.append(f"{wer}: Nummer folgt auf {letzte} (Eintrag fehlt?)")
            letzte = int(nr)
        if "[?]" in e.get("text", ""):
            warn.append(f"{wer}: unlesbare Stelle")
    return warn


def lexikon():
    woerter = set()
    for f in AUS.rglob("korrekturen/*.txt"):
        woerter.update(re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]{3,}\b", f.read_text(encoding="utf-8")))
    return "\nBereits bestaetigte Woerter/Namen aus dieser Gemeinde: " + ", ".join(sorted(woerter)[:600]) if woerter else ""


def schriftseiten(titel, d, warn):
    def schrift(g):
        try:
            return ImageFont.truetype("arial.ttf", g)
        except OSError:  # Linux-Container
            return ImageFont.truetype("DejaVuSans.ttf", g)
    zeilen = [(titel, False), (d.get("ueberschrift", ""), False), ("", False)]
    for e in d["eintraege"]:
        unsicher = [u for u in e.get("unsicher") or [] if isinstance(u, str) and u]
        kopf = " ".join(str(e.get(k, "")) for k in ("nr", "art", "datum") if e.get(k))
        for z in [kopf] + textwrap.wrap(e.get("text", ""), 80):
            zeilen.append((z, "[?]" in z or any(u in z for u in unsicher)))
        zeilen.append(("", False))
    if warn:
        zeilen.append(("Pruefhinweise:", False))
        zeilen += [(z, False) for w in warn for z in textwrap.wrap(w, 80)]
    seiten = []
    for start in range(0, len(zeilen), 55):
        im = Image.new("RGB", (1240, 1754), "white")
        stift = ImageDraw.Draw(im)
        for n, (text, gelb) in enumerate(zeilen[start:start + 55]):
            y = 70 + n * 30
            if gelb:
                stift.rectangle((65, y, 1180, y + 28), fill="#fff2a8")
            stift.text((70, y), text, fill="black", font=schrift(24))
        seiten.append(im)
    return seiten


def verarbeite(pfad, ordner=None, nur=None):
    buch, titel = pfad.parent.relative_to(QUELLE).as_posix(), pfad.parent.name
    ordner = ordner or AUS / buch
    ordner.mkdir(parents=True, exist_ok=True)
    profil = INFO.get(buch, {}).get("profil", "kirchenbuch")
    cloud = [GRATIS[0], GRATIS[1]] if nur_gratis else LESER
    modelle = cloud
    if profil == "kirchenbuch" and any(teil in buch for teil in GPU_ZWEITLESER) and gpu_da():
        modelle = [LESER[0], "trocr/19"]
    uebersprungen = []
    for kurz, seite, bild in haelften(pfad, teile(buch, pfad.name)):
        name = f"{pfad.stem}_{kurz}"
        ziel = ordner / f"{name}.json"
        if ziel.exists() or nur not in (None, kurz):
            continue
        fehler = ordner / "fehler" / f"{name}.txt"
        try:
            print(f"  {buch} {name}")
            info_ = dict(buch=buch, seite=name, bild=bild)
            prompt = PROMPTS[profil].format(buch=titel, seitentext=(SEITE_DOPPELT if teile(buch, pfad.name) == "lr" else SEITE_EINZELN).format(seite=seite)) + lexikon()
            lesungen = []
            for i, m in enumerate(modelle):
                roh = ordner / "roh" / f"{name}.{i}.json"
                if not roh.exists():
                    melde(schritt=2 + i, text=f"{'Erste' if i == 0 else 'Zweite'} Lesung ({'GPU' if m.startswith('trocr/') else m})", **info_)
                    roh.parent.mkdir(exist_ok=True)
                    ohne = [x["modell"] for x in lesungen]
                    try:
                        d = frage(m, prompt, bild, ohne=ohne)
                    except (requests.RequestException, KeyError, ValueError) as e:
                        if not m.startswith("trocr/"):
                            raise
                        print(f"    PC-Helfer ausgefallen ({e}), Cloud liest als Zweiter")
                        m = cloud[1]
                        d = frage(m, prompt, bild, ohne=ohne)
                    roh.write_text(json.dumps({"modell": m, **d}, ensure_ascii=False, indent=1), encoding="utf-8")
                lesungen.append(json.loads(roh.read_text(encoding="utf-8")))
            ang = list(dict.fromkeys(a for l in lesungen for a in l.get("angeschnitten") or [] if isinstance(a, str) and a))
            with _sperre:
                geteilt_falsch = ang and kurz != "e" and nur is None and register.ganz_lesen(AUS, buch, pfad.name)
            if geteilt_falsch:
                print(f"    Text laeuft ueber den Schnitt, lese {pfad.stem} als ganze Doppelseite")
                INFO[buch]["doppelt"][pfad.name] = False
                return verarbeite(pfad, ordner)
            gleich = aehnlich(klartext(lesungen[0]), klartext(lesungen[1])) if len(lesungen) > 1 else None
            d = lesungen[0]
            schwelle = SCHWELLE
            if len(lesungen) > 1 and (lesungen[1]["modell"].startswith("trocr/") or nur_gratis):
                # TrOCR liest keine Spalten/Zahlen: Wortvergleich, Abweichungen nur markieren statt bezahlt nachfragen
                gesamt = fehlt = 0
                for e in d["eintraege"]:
                    offen, n = unbestaetigt(e.get("text", ""), klartext(lesungen[1]))
                    e["unsicher"] = list(e.get("unsicher") or []) + offen
                    gesamt, fehlt = gesamt + n, fehlt + len(offen)
                gleich, schwelle = 1 - fehlt / max(gesamt, 1), 0 if nur_gratis else 0.5
            if gleich is not None and gleich < schwelle:
                melde(schritt=4, text="Schiedsrichter", **info_)
                d = frage(SCHIEDSRICHTER, prompt + "\n\nZwei Lesungen weichen ab. Entscheide anhand des Bildes; "
                          "wo du nicht sicher bist, trage das Wort in \"unsicher\" ein.\nLesung A:\n" +
                          klartext(lesungen[0]) + "\n\nLesung B:\n" + klartext(lesungen[1]), bild)
            melde(schritt=5, text="Plausibilitaet pruefen und speichern", **info_)
            warn = pruefe(d["eintraege"], titel)
            if ang:
                warn.append("Am Bildrand abgeschnitten: " + "; ".join(ang[:6]))
            if nur_gratis:
                warn.insert(0, "Gratis-Modus: ohne Schiedsrichter, markierte Woerter selbst pruefen")
            d.update(quelle=str(pfad), seite=seite, uebereinstimmung=gleich, warnungen=warn,
                     modelle=[x["modell"] for x in lesungen])
            d.pop("modell", None)
            (ordner / f"{name}.txt").write_text(klartext(d), encoding="utf-8")
            original = Image.open(io.BytesIO(bild))
            rest = schriftseiten(f"{buch} / {name}", d, warn)
            original.save(ordner / f"{name}.pdf", save_all=True, append_images=rest, resolution=150)
            (ordner / f"{name}.md").write_text(
                f"# {buch} / {name}\n\n{klartext(d)}\n\n## Pruefhinweise\n" + "\n".join("- " + w for w in warn), encoding="utf-8")
            ziel.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")  # zuletzt = fertig
            fehler.unlink(missing_ok=True)
        except SeiteUnlesbar as e:  # nur diese Seite fehlt; sie bleibt sichtbar und wird beim naechsten Lauf wieder versucht
            fehler.parent.mkdir(exist_ok=True)
            fehler.write_text(str(e), encoding="utf-8")
            uebersprungen.append((name, str(e)))
    return uebersprungen


def korrigiere(buch, name):
    """Korrektur in PDF, MD und JSON uebernehmen. Die .txt bleibt Maschinenlesung, sonst misst bewerten sich selbst."""
    k, ziel = korrektur(buch, name), AUS / buch / f"{name}.json"
    if not (k.exists() and ziel.exists()):
        return
    text = k.read_text(encoding="utf-8")
    d = json.loads(ziel.read_text(encoding="utf-8"))
    d["korrigiert"] = text
    stamm, kurz = name.rsplit("_", 1)
    bild = next(b for h, _, b in haelften(QUELLE / buch / f"{stamm}.jpg", teile(buch, f"{stamm}.jpg")) if h == kurz)
    blatt = {"ueberschrift": d.get("ueberschrift", ""),
             "eintraege": [{"text": t} for t in re.split(r"\n\s*\n", text) if t.strip()]}
    Image.open(io.BytesIO(bild)).save(ziel.with_suffix(".pdf"), save_all=True, resolution=150,
                                      append_images=schriftseiten(f"{buch} / {name} (korrigiert)", blatt, []))
    ziel.with_suffix(".md").write_text(f"# {buch} / {name} (korrigiert)\n\n{text}", encoding="utf-8")
    ziel.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def kennzahlen(d):
    """Wie viel steckt drin? Mehr heisst nicht richtiger."""
    e = d["eintraege"]
    felder = sum(bool(x.get(k)) for x in e for k in ("nr", "datum", "datum_tod", "datum_begraebnis", "geburtsdatum", "orte"))
    felder += sum(v is not None for x in e for v in (x.get("alter") or {}).values())
    felder += sum(bool(p.get("name")) for x in e for p in x.get("personen") or [])
    return {"Eintraege": len(e), "ausgefuellte Felder": felder, "Woerter": len(klartext(d).split()),
            "unlesbar [?]": klartext(d).count("[?]"), "unsichere Woerter": sum(len(x.get("unsicher") or []) for x in e),
            "Warnungen": len(d.get("warnungen") or [])}


def seitennamen(buch):
    """Alle Seiten eines Buchs in Lesereihenfolge (aus den Scans), auch die noch nicht gelesenen."""
    return [f"{b.stem}_{k}" for b in sorted((QUELLE / buch).glob("*.jpg")) for k in teile(buch, b.name)]


def fehlerliste(buch):
    """Seiten, die nicht gelesen werden konnten (z.B. Antwort abgeschnitten), mit Grund. Verschwindet, sobald die Seite gelingt."""
    return [(f.stem, f.read_text(encoding="utf-8")) for f in sorted((AUS / buch / "fehler").glob("*.txt"))
            if not (AUS / buch / f"{f.stem}.json").exists()]


def _pdf_text(s):
    s = s.replace("ſ", "s").replace("\t", " ")
    return s.encode("cp1252", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_pdf(ziel, zeilen):
    """Schlichte Text-PDF ohne Zusatzpaket. zeilen = [(Text, fett)].
    shortcut: Standardschrift Helvetica, Zeichen ausserhalb Windows-1252 werden zu '?'; bei Bedarf auf fpdf2 mit TTF umstellen."""
    pro = 57
    seiten = [zeilen[i:i + pro] for i in range(0, len(zeilen), pro)] or [[]]
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    kinder = []
    for s in seiten:
        inhalt = ("BT 13 TL 50 790 Td\n" + "".join(
            f"/{'F2' if fett else 'F1'} {12 if fett else 10} Tf ({_pdf_text(t)}) Tj T*\n" for t, fett in s) + "ET").encode("latin-1")
        objs.append(b"<< /Length %d >>\nstream\n" % len(inhalt) + inhalt + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                    b"/Contents %d 0 R >>" % (len(objs)))
        kinder.append(len(objs))
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{k} 0 R" for k in kinder).encode(), len(kinder))
    pdf, stellen = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        stellen.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    pdf += (b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in stellen) +
            b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, len(pdf)))
    ziel.write_bytes(bytes(pdf))


def _csv(pfad, kopf, zeilen):
    zelle = lambda v: "'" + v if str(v).startswith(("=", "+", "-", "@")) else v  # keine Excel-Formeln
    with open(pfad, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(kopf)
        w.writerows([zelle(v) for v in z] for z in zeilen)


def gesamt(buch, pdf=False):
    """Buchweite Dateien: Text (mit fortlaufender Seitenzahl), JSON-Zeilen fuer die KI, Personenliste fuer Excel,
    mit pdf=True auch eine Text-PDF. Gibt die Personenzeilen fuer die Gesamtdatei der uebergeordneten Ordner zurueck."""
    seiten = [(f.stem, json.loads(f.read_text(encoding="utf-8"))) for f in sorted((AUS / buch).glob("*.json"))]
    fehler = fehlerliste(buch)
    if not seiten and not fehler:
        return []
    ziel = AUS / buch / "_gesamt"
    ziel.mkdir(exist_ok=True)
    nummer = {n: i for i, n in enumerate(seitennamen(buch), 1)}  # stabil, auch wenn Seiten noch fehlen
    text = lambda d: d.get("korrigiert") or klartext(d)
    kopf = "".join(f"\n> Nicht gelesen: {n} ({g})" for n, g in fehler)
    (ziel / "buch.md").write_text(f"# {buch}\n{kopf}\n" + "".join(
        f"\n## Seite {nummer.get(n, '?')} ({n})\n\n{text(d)}\n" for n, d in seiten), encoding="utf-8")
    (ziel / "buch.jsonl").write_text("\n".join(json.dumps({"seite": n, "lfd": nummer.get(n), **d}, ensure_ascii=False) for n, d in seiten), encoding="utf-8")
    zeilen = [(p["name"], p.get("rolle", ""), e.get("art", ""), e.get("datum", ""), e.get("nr", ""), n)
              for n, d in seiten for e in d["eintraege"] for p in e.get("personen") or [] if p.get("name")]
    _csv(ziel / "personen.csv", ["Name", "Rolle", "Art", "Datum", "Nr", "Seite"], zeilen)
    if pdf:
        z = [(buch, True), ("", False)] + [(f"Nicht gelesen: {n} ({g})", False) for n, g in fehler]
        for n, d in seiten:
            z += [("", False), (f"Seite {nummer.get(n, '?')} ({n})", True)]
            z += [(w, False) for absatz in text(d).split("\n") for w in textwrap.wrap(absatz, 92) or [""]]
        text_pdf(ziel / "buch.pdf", z)
    return [z[:5] + (buch, z[5]) for z in zeilen]


def gesamt_alle(pdf_fuer=None):
    """Alle Gesamtdateien neu. pdf_fuer = Buecher, fuer die auch die PDF entsteht (None = alle).
    Je uebergeordnetem Ordner (z.B. je Ort) entsteht eine personen.csv mit allen Personen darunter."""
    oben = {}
    for buch in BUECHER:
        zeilen = gesamt(buch, pdf=pdf_fuer is None or buch in pdf_fuer)
        for ordner in Path(buch).parents:
            oben.setdefault(ordner.as_posix(), []).extend(zeilen)
    # eine Gesamtdatei, die nur eine Kopie des einzigen Unterordners waere, entfaellt
    oben = {o: z for o, z in oben.items() if not any(o2 != o and len(z2) == len(z) and (o == "." or o2.startswith(o + "/")) for o2, z2 in oben.items())}
    for ordner, zeilen in oben.items():
        if zeilen:
            ziel = AUS / ("" if ordner == "." else ordner) / "_gesamt"
            ziel.mkdir(parents=True, exist_ok=True)
            _csv(ziel / "personen.csv", ["Name", "Rolle", "Art", "Datum", "Nr", "Buch", "Seite"], zeilen)


def bericht():
    zeilen = ["seite\tuebereinstimmung\twarnungen"]
    for buch in BUECHER:
        for f in sorted((AUS / buch).glob("*.json")):
            d = json.loads(f.read_text(encoding="utf-8"))
            g = d.get("uebereinstimmung")
            zeilen.append(f"{buch}/{f.stem}\t{'' if g is None else round(g, 2)}\t{len(d['warnungen'])}")
    AUS.mkdir(exist_ok=True)
    (AUS / "pruefliste.tsv").write_text("\n".join(zeilen), encoding="utf-8")
    print(f"{len(zeilen) - 1} Seiten fertig, Pruefliste: {AUS / 'pruefliste.tsv'}")


def messwerte():
    """Je Modell: (mittlere Uebereinstimmung mit den Korrekturen, Anzahl Seiten)."""
    werte = {}
    for k in AUS.rglob("korrekturen/*.txt"):
        soll = k.read_text(encoding="utf-8")
        ordner = k.parent.parent
        kandidaten = [(json.loads(r.read_text(encoding="utf-8")) for r in sorted(ordner.glob(f"roh/{k.stem}.*.json")))]
        for d in kandidaten[0]:
            werte.setdefault(d["modell"], []).append(aehnlich(klartext(d), soll))
        fertig = ordner / f"{k.stem}.txt"
        if fertig.exists():
            werte.setdefault("Endergebnis", []).append(aehnlich(fertig.read_text(encoding="utf-8"), soll))
    return {m: (sum(w) / len(w), len(w)) for m, w in sorted(werte.items())}


def bewerten():
    werte = messwerte()
    if not werte:
        sys.exit(f"Keine Korrekturen in {AUS}")
    for m, (mittel, n) in werte.items():
        print(f"{m:35} {mittel:.1%}  ({n} Seiten)")


def selbsttest():
    e = [{"nr": "1", "datum_tod": "1818-08-13", "datum_begraebnis": "1818-08-17", "text": "a"},
         {"nr": "3", "datum_tod": "1818-08-13", "datum_begraebnis": "1818-08-01", "geburtsdatum": "1745-04-09",
          "alter": {"jahre": 60}, "text": "[?]"}]
    w = pruefe(e, "Beerdigte 1801-1859")
    assert len(w) == 4, w
    assert pruefe(e[:1], "Beerdigte 1801-1859") == []
    assert parse('```json\n{"eintraege": []}\n```') == {"eintraege": []}
    im = io.BytesIO()
    Image.new("RGB", (100, 200)).save(im, "JPEG")
    assert [k for k, _, _ in haelften(io.BytesIO(im.getvalue()), "e")] == ["e"]
    assert [k for k, _, _ in haelften(io.BytesIO(im.getvalue()))] == ["l", "r"]
    assert aehnlich("Anne  Egbers", "anne egbers") == 1
    assert aehnlich("Bau\u00ac\nmann", "Baumann") == 1
    assert unbestaetigt("Munder-\nloh Schmidt", "Munderloh")[0] == ["Schmidt"]
    global frage_eins, verbrauch
    zaehler, verbrauch = verbrauch, lambda modell=None: {}  # Test zaehlt nicht mit
    echt, frage_eins = frage_eins, lambda m, p, b, kontingent=False: None if m == GRATIS[0] else {"eintraege": []}
    assert frage(GRATIS[0], "", b"")["modell"] == GRATIS[1]
    def abgeschnitten(m, p, b, kontingent=False):
        if m == GRATIS[0]:
            raise SeiteUnlesbar(m)
        return {"eintraege": []}
    frage_eins = abgeschnitten
    _leer.clear()
    assert frage(GRATIS[0], "", b"")["modell"] == GRATIS[1] and GRATIS[0] not in _leer  # naechstes Modell, Limit unberuehrt
    frage_eins = lambda m, p, b, kontingent=False: {"eintraege": []}
    _leer.clear()
    _leer.update(GRATIS)
    assert frage(GRATIS[0], "", b"")["modell"] == ABO[0]  # Gratis leer: erst dann das Abo
    global nur_gratis
    nur_gratis = True
    try:
        frage(GRATIS[0], "", b"")
        raise AssertionError("Abo trotz 'Nur kostenlos' benutzt")
    except SystemExit:
        nur_gratis = False
    frage_eins, verbrauch = echt, zaehler
    _leer.clear()
    import tempfile
    global AUS, BUECHER
    alt = AUS, BUECHER
    with tempfile.TemporaryDirectory() as t:
        AUS, BUECHER = Path(t), ["Ort/B1", "Ort/B2"]
        for b, name in (("Ort/B1", "Bild_0002_l"), ("Ort/B2", "Bild_0001_e")):
            (AUS / b).mkdir(parents=True)
            (AUS / b / f"{name}.json").write_text(json.dumps({"eintraege": [{"text": "Anna (geb. \u017fchmidt) =", "personen": [{"name": "=Anna", "rolle": "x"}]}]}), encoding="utf-8")
        (AUS / "Ort" / "B1" / "fehler").mkdir()
        (AUS / "Ort" / "B1" / "fehler" / "Bild_0002_r.txt").write_text("Antwort abgeschnitten", encoding="utf-8")
        gesamt_alle()
        assert "Nicht gelesen: Bild_0002_r" in (AUS / "Ort" / "B1" / "_gesamt" / "buch.md").read_text(encoding="utf-8")
        oben = (AUS / "Ort" / "_gesamt" / "personen.csv").read_text(encoding="utf-8-sig").splitlines()
        assert len(oben) == 3 and "'=Anna" in oben[1] and oben[0].endswith("Buch;Seite"), oben
        assert not (AUS / "_gesamt" / "personen.csv").exists()  # Wurzel waere nur eine Kopie von "Ort"
        pdf = (AUS / "Ort" / "B1" / "_gesamt" / "buch.pdf").read_bytes()
        assert pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF") and b"(Seite ? \\(Bild_0002_l\\)) Tj" in pdf
        x = int(pdf.rsplit(b"startxref\n", 1)[1].split()[0])
        for i, z in enumerate(pdf[x:].split(b"\n")[3:8]):  # Verweise zeigen auf "<n> 0 obj"
            if z.endswith(b" n "):
                assert pdf[int(z[:10]):].startswith(b"%d 0 obj" % (i + 1))
    AUS, BUECHER = alt
    register.selbsttest()
    global LOKAL_URL
    merke, LOKAL_URL = LOKAL_URL, "http://127.0.0.1:9"  # niemand antwortet dort
    assert not gpu_da()
    LOKAL_URL = merke
    print("ok")


if __name__ == "__main__":
    befehl = sys.argv[1] if len(sys.argv) > 1 else ""
    if befehl in ("test", "lauf"):
        filter_ = sys.argv[2] if len(sys.argv) > 2 else ""
        abgleichen()
        print(*HINWEISE, *EREIGNISSE, sep="\n")
        for buch in (b for b in BUECHER if filter_ in b):
            bilder = sorted((QUELLE / buch).glob("*.jpg"))
            if befehl == "test":
                bilder = [bilder[len(bilder) // 3], bilder[2 * len(bilder) // 3]]
            for b in bilder:
                for n, grund in verarbeite(b):
                    print(f"UEBERSPRUNGEN {buch} {n}: {grund}")
        gesamt_alle()
        bericht()
    elif befehl == "gesamt":
        abgleichen()
        gesamt_alle()
    elif befehl == "bewerten":
        bewerten()
    elif befehl == "selbsttest":
        selbsttest()
    else:
        print(__doc__)
