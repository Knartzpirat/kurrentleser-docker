"""Kirchenbuch-Pipeline: zwei Leser, Schiedsrichter, Plausibilitaet, PDF. Fassung fuer den Docker-Container.

python kb.py test            je 2 Seiten aus jedem Buch
python kb.py lauf [TEIL]     alle Seiten (TEIL = Teil des Buchordners, z.B. 1801)
python kb.py bewerten        Modelle gegen deine Korrekturen messen
python kb.py selbsttest
Fertige Schritte werden uebersprungen: nach Abbruch einfach neu starten.
"""
import itertools, base64, contextlib, csv, difflib, io, json, os, re, shutil, sys, textwrap, threading, time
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


# ---- Mehrere gleichzeitig: je Buch kommt eines nach dem anderen dran, und nie liegt eine halbe Datei da ----
_sperren = {}


def sperre(buch):
    """Alles, was Dateien eines Buchs liest und zurueckschreibt, laeuft darunter (auch verschachtelt)."""
    return _sperren.setdefault(buch, threading.RLock())


def schreibe(ziel, inhalt):
    """Erst daneben schreiben, dann tauschen. Windows verweigert das Tauschen, solange jemand liest: kurz warten."""
    neu = ziel.with_name(f"{ziel.name}.{threading.get_ident()}.neu")
    if isinstance(inhalt, str):
        neu.write_text(inhalt, encoding="utf-8")
    else:
        neu.write_bytes(inhalt)
    for versuch in itertools.count():
        try:
            return os.replace(neu, ziel)
        except PermissionError:
            if versuch > 100:
                neu.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


_einst_sperre = threading.Lock()


def speichere_einst():
    with _einst_sperre:
        for versuch in itertools.count():
            try:
                text = json.dumps(einst, ensure_ascii=False, indent=1)
                break
            except RuntimeError:  # "dictionary changed size during iteration"
                if versuch > 100:
                    raise
        schreibe(EINST, text)
        EINST.chmod(0o600)  # enthaelt API-Keys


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


_abgleich_sperre = threading.Lock()


def abgleichen():
    """Quelle einlesen und das Register nachfuehren; verschobene Eingangsordner ziehen ihre Ergebnisse mit."""
    with _abgleich_sperre:
        return _abgleichen()


def _abgleichen():
    global BUECHER, INFO, HINWEISE
    buecher, info, hinweise = [], {}, []  # erst fertig bauen: andere Anfragen sehen nie eine leere Liste
    if not QUELLE.is_dir():
        hinweise.append(f"Quellordner nicht gefunden: {QUELLE}. Unter 'Ordner' den neuen Ort angeben.")
    elif einst.get("gesehen") == str(AUS) and not (AUS / register.DATEI).exists():
        hinweise.append(f"Ausgabeordner nicht gefunden: {AUS}. Wurde er verschoben? Unter 'Ordner' den neuen Ort angeben, "
                        "sonst wird alles noch einmal gelesen.")
    else:
        info, hinweise, neu = register.abgleich(QUELLE, AUS)
        buecher = list(info)
        EREIGNISSE.extend(neu)
        if einst.get("gesehen") != str(AUS):
            einst["gesehen"] = str(AUS)
            speichere_einst()
    BUECHER, INFO, HINWEISE = buecher, info, hinweise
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

# Alle Dienste sprechen die OpenAI-Schnittstelle. Adresse und Key kommen aus den Einstellungen.
DIENSTE = {"omniroute": ("OmniRoute", OMNI), "lmstudio": ("LM Studio (lokal)", "http://localhost:1234/v1"),
           "ollama": ("Ollama (lokal)", "http://localhost:11434/v1"),
           "gemini": ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
           "openai": ("OpenAI", "https://api.openai.com/v1"), "anthropic": ("Anthropic", "https://api.anthropic.com/v1")}
LOKAL = ("lmstudio", "ollama")
AUFGABEN = ("leser1", "leser2", "schiedsrichter", "tags")


def alle_dienste():
    """Die festen Dienste und die selbst hinzugefuegten: {id: (Name, Standardadresse)}."""
    eigene = {d: (e["name"], "") for d, e in einst.get("dienste", {}).items() if d not in DIENSTE and e.get("name")}
    return {**DIENSTE, **eigene}


def adresse(dienst):
    return einst.get("dienste", {}).get(dienst, {}).get("url") or alle_dienste()[dienst][1]


def schluessel(dienst):
    k = einst.get("dienste", {}).get(dienst, {}).get("key", "")
    if not k and dienst == "omniroute" and adresse(dienst) == OMNI:  # Key aus der Umgebung nie an eine andere Adresse
        k = api_key()
    return k


def zugang(dienst):
    """(Adresse, Header) fuer einen Dienst."""
    url, k = adresse(dienst), schluessel(dienst)
    if not url:
        sys.exit(f"{alle_dienste()[dienst][0]}: keine Adresse, unter Einstellungen eintragen")
    kopf = {"Authorization": "Bearer " + k} if k else {}
    if dienst == "anthropic" and k:
        kopf.update({"x-api-key": k, "anthropic-version": "2023-06-01"})
    return url.rstrip("/"), kopf


def dienst_speichern(dienst, url, key, name="", ist_lokal=False):
    """dienst="" legt einen neuen eigenen Dienst an. Gibt die id zurueck."""
    name, neu = " ".join(name.split())[:40], not dienst
    if neu:
        if not name or not url.strip():
            raise ValueError("Name und Adresse angeben")
        dienst = "eigen-" + os.urandom(4).hex()
    elif dienst not in alle_dienste():
        raise ValueError("unbekannter Dienst")
    url = url.strip().rstrip("/")
    if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-_\[\]:]+(/[A-Za-z0-9.\-_/]*)?", url):
        raise ValueError("Adresse bitte als http://name:port/v1 angeben")
    alle = einst.setdefault("dienste", {})
    alt = alle.get(dienst, {})
    gleiche = not neu and (url or alle_dienste()[dienst][1]) == adresse(dienst)
    # ein gespeicherter Key geht nie an eine neue Adresse; "-" loescht ihn
    key = "" if key.strip() == "-" else key.strip() or (alt.get("key", "") if gleiche else "")
    eigen = {} if dienst in DIENSTE else {"name": name or alt["name"], "lokal": bool(ist_lokal)}
    alle[dienst] = {"url": url, "key": key, **eigen}
    speichere_einst()
    return dienst


def dienst_entfernen(dienst):
    """Nur eigene Dienste; Aufgaben, die ihn nutzten, laufen danach wieder automatisch."""
    if dienst in DIENSTE or dienst not in alle_dienste():
        raise ValueError("dieser Dienst laesst sich nicht entfernen")
    del einst["dienste"][dienst]
    einst["rollen"] = {a: {**r, "ersatz": [e for e in r.get("ersatz", []) if e["dienst"] != dienst]}
                       for a, r in einst.get("rollen", {}).items() if r.get("dienst") != dienst}
    speichere_einst()


def dienste_liste():
    """Fuer die Oberflaeche: ohne die Keys selbst."""
    return [{"id": d, "name": n, "url": adresse(d), "eigen": d not in DIENSTE,
             "lokal": bool(einst.get("dienste", {}).get(d, {}).get("lokal")), "key": bool(einst.get("dienste", {}).get(d, {}).get("key") or
             (d == "omniroute" and adresse(d) == OMNI and os.environ.get("OMNIROUTE_API_KEY")))} for d, (n, _) in alle_dienste().items()]


def modelle_von(dienst):
    if dienst not in alle_dienste():
        raise ValueError("unbekannter Dienst")
    try:
        url, kopf = zugang(dienst)
        r = requests.get(url + "/models", headers=kopf, timeout=10)
        r.raise_for_status()
        return sorted(str(m["id"]) for m in r.json()["data"])
    except requests.ConnectionError:
        raise ValueError(f"Keine Verbindung zu {adresse(dienst)}. Läuft der Server? (LM Studio: Developer → Start Server)")
    except requests.HTTPError as e:
        raise ValueError(f"Der Dienst lehnt die Anfrage ab (Fehler {e.response.status_code}). API-Key und Adresse pruefen.")
    except (SystemExit, requests.RequestException, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"Keine Verbindung: {e}")


_favoriten_sperre = threading.Lock()


def favorit_setzen(modell, an):
    """Gemerkte Modelle stehen in jeder Auswahl oben."""
    if not bekanntes_modell(modell) or len(modell) > 300:
        raise ValueError("unbekanntes Modell")
    with _favoriten_sperre:
        liste = [m for m in einst.get("favoriten", []) if m != modell] + ([modell] if an else [])
        einst["favoriten"] = liste
        speichere_einst()
    return liste


def rollen_speichern(q):
    def eintrag(r, aufgabe):
        d, m = str(r.get("dienst", "")), str(r.get("modell", "")).strip()
        if d not in alle_dienste() or not m:
            raise ValueError("zu jedem gewaehlten Dienst gehoert ein Modell")
        return {"dienst": d, "modell": m, "nurtext": bool(r.get("nurtext")) and aufgabe.startswith("leser")}

    neu = {}
    for a in AUFGABEN:
        r = q.get(a) or {}
        d = str(r.get("dienst", ""))
        if d == "keiner" and a in ("leser2", "schiedsrichter"):
            neu[a] = {"dienst": d}
        elif d:
            neu[a] = {**eintrag(r, a), "ersatz": [eintrag(e, a) for e in r.get("ersatz") or [] if e.get("dienst")]}
    einst["rollen"] = neu
    speichere_einst()


def ersatz(aufgabe):
    """Was der Reihe nach einspringt, wenn das Kontingent des gewaehlten Modells aufgebraucht ist."""
    return [f"{e['dienst']}:{e['modell']}" for e in einst.get("rollen", {}).get(aufgabe, {}).get("ersatz", [])]


def wahl(aufgabe, sonst):
    """Modell fuer eine Aufgabe: 'dienst:modell' aus den Einstellungen, None = abgeschaltet, sonst die Automatik."""
    r = einst.get("rollen", {}).get(aufgabe, {})
    if r.get("dienst") == "keiner":
        return None
    return f"{r['dienst']}:{r['modell']}" if r.get("dienst") else sonst


def nur_text(modell):
    """OCR-Modelle (z.B. LightOnOCR) bekommen nur das Bild und antworten mit reinem Text."""
    alle = [e for r in einst.get("rollen", {}).values() for e in (r, *r.get("ersatz", []))]
    passend = [e for e in alle if f"{e.get('dienst')}:{e.get('modell')}" == modell]
    if passend:
        return any(e.get("nurtext") for e in passend)
    return "ocr" in modell.partition(":")[2].lower()  # selbst gefundene Modelle: am Namen erkennen


def lokal(modell):
    d = (modell or "").partition(":")[0]
    return d in LOKAL or bool(einst.get("dienste", {}).get(d, {}).get("lokal"))


def kostenlos(modell):
    return lokal(modell) or modell.removeprefix("omniroute:") in GRATIS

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


nur_gratis = False  # True: nur kostenlose Modelle, kein Abo, kein Schiedsrichter
melde = lambda **kw: None  # die GUI haengt hier ihre Fortschrittsanzeige ein
warte = lambda sekunden: time.sleep(sekunden)  # die GUI bricht die Wartezeit bei "Anhalten" ab
zaehle = lambda token, sekunden: None  # ebenso: wie weit die laufende Antwort ist


def verbrauch(modell=None, **mess):
    """Nutzung dieses Werkzeugs je Modell und Google-Tag (Wechsel 9 Uhr deutscher Zeit): n Antworten, ein/aus Tokens,
    sek Rechenzeit. Aeltere Staende ohne Details (nur eine Zahl) werden uebernommen."""
    with _sperre:
        f = DATEN / "verbrauch.json"
        alle = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        heute = str((datetime.now(timezone.utc) - timedelta(hours=8)).date())
        tag = {m: v if isinstance(v, dict) else {"n": v} for m, v in alle.get(heute, {}).items()}
        if modell:
            z = tag.setdefault(modell, {})
            z["n"] = z.get("n", 0) + 1
            for k, v in mess.items():
                z[k] = round(z.get(k, 0) + v, 1)
            alle[heute] = tag
            f.write_text(json.dumps(alle, indent=1), encoding="utf-8")
        return tag


# ---- Protokoll: eine Zeile je KI-Anfrage und je Lauf. Nie Seitentexte, nie Keys ----
_wofuer = threading.local()


@contextlib.contextmanager
def wofuer(**felder):
    """Wofuer die Anfragen darin gestellt werden (Aufgabe, Buch, Seite)."""
    alt = getattr(_wofuer, "felder", {})
    _wofuer.felder = {**alt, **felder}
    try:
        yield
    finally:
        _wofuer.felder = alt


def protokolliere(art, **felder):
    zeile = {"zeit": datetime.now().isoformat(timespec="seconds"), "art": art, **getattr(_wofuer, "felder", {}), **felder}
    try:
        with _sperre, open(DATEN / "protokoll.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(zeile, ensure_ascii=False) + "\n")
    except OSError as e:  # ein volles Laufwerk darf den Lauf nicht wegen des Protokolls anhalten
        print(f"    Protokoll: {e}")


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
        sys.exit("API-Key fuer OmniRoute fehlt, unter Einstellungen eintragen")
    return k


def parse(antwort):
    d = json.loads(antwort[antwort.index("{"): antwort.rindex("}") + 1])
    if not isinstance(d.get("eintraege"), list):
        raise ValueError("kein 'eintraege' im JSON")
    return d


class SeiteUnlesbar(Exception):
    """Ein Modell liefert fuer diese Seite nichts Brauchbares (z.B. Antwort abgeschnitten). Dasselbe noch einmal zu fragen hilft nicht."""


KONTEXT = 16384  # Bild, Anweisung und Antwort einer Seite


def lmstudio_laden(name, url, kopf):
    """Andere Sprachmodelle raus, dieses mit genug Kontext laden. Ohne die Schnittstelle laedt LM Studio selbst."""
    basis = url.removesuffix("/v1") + "/api/v1/models"
    try:
        r = requests.get(basis, headers=kopf, timeout=10)
        r.raise_for_status()
        alle = r.json()["models"]
        ziel = next(m for m in alle if m["key"] == name)
        kontext = min(KONTEXT, ziel.get("max_context_length") or KONTEXT)
        if any(i["config"]["context_length"] >= kontext for i in ziel["loaded_instances"]):
            return
        for m in alle:
            if m.get("type") == "llm":
                for i in m["loaded_instances"]:
                    requests.post(basis + "/unload", json={"instance_id": i["id"]}, headers=kopf, timeout=60).raise_for_status()
        requests.post(basis + "/load", json={"model": name, "context_length": kontext}, headers=kopf, timeout=900).raise_for_status()
    except (requests.RequestException, ValueError, KeyError, TypeError, StopIteration) as e:
        print(f"    LM Studio laedt selbst ({type(e).__name__})")


def stueckweise(r):
    """Antwort, die Wort fuer Wort kommt, mitzaehlen und zur gewohnten Form zusammensetzen (ein Stueck ist etwa ein Token)."""
    text, ende, usage, n, start = [], None, {}, 0, None
    zaehle(0, 0)
    for zeile in r.iter_lines():
        if not zeile.startswith(b"data:") or zeile.endswith(b"[DONE]"):
            continue
        d = json.loads(zeile[5:])
        usage = d.get("usage") or usage
        for w in d.get("choices") or []:
            teil = w.get("delta") or {}
            ende = w.get("finish_reason") or ende
            if teil.get("content") or teil.get("reasoning_content"):
                text.append(teil.get("content") or "")
                start, n = start or time.time(), n + 1
                zaehle(n, time.time() - start)
    if ende is None:
        raise ValueError("Antwort brach ab")
    return {"choices": [{"finish_reason": ende, "message": {"content": "".join(text)}}], "usage": usage}


def frage(modell, prompt, bild, ohne=(), ersatz=()):
    """Gratis- und Abo-Modelle sind Ketten: ist eines am Limit, kommt das naechste, Kostenloses immer zuerst."""
    if ersatz:  # selbst gewaehlte Reihenfolge
        kette = [m for m in (modell, *ersatz) if not nur_gratis or kostenlos(m)]
    elif modell in GRATIS:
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
             if nur_gratis else "Alle Modelle am Limit. Später neu starten, Fertiges bleibt erhalten.")


def frage_eins(modell, prompt, bild, kontingent=False, versuche=5):
    """Gibt bei kontingent=True None zurueck, wenn das Modell zweimal mit 402/429/503 antwortet."""
    voll = 0
    dienst, _, name = modell.partition(":")
    if dienst not in alle_dienste() or not name:  # Automatik: Modellnamen ohne Dienst laufen ueber OmniRoute
        dienst, name = "omniroute", modell
    url, kopf = zugang(dienst)
    inhalt = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(bild).decode()}}]
    if not nur_text(modell):
        inhalt.insert(0, {"type": "text", "text": prompt})
    body = {"model": name, "stream": False, "max_tokens": 16000, "messages": [{"role": "user", "content": inhalt}]}
    if dienst == "lmstudio":
        lmstudio_laden(name, url, kopf)
        if not nur_text(modell):  # OCR-Modelle denken nicht nach, LM Studio warnt sonst bei jeder Anfrage
            body["reasoning_effort"] = "none"  # langes "Nachdenken" kostet lokal Minuten je Seite
    if lokal(modell) and nur_text(modell):
        # eine Seite braucht 500 bis 2700; wer mehr schreibt, haengt in einer Wiederholung (mit wenig Zufall seltener)
        body.update(max_tokens=4000, temperature=0.2, top_p=0.9)
    if lokal(modell):  # lokal dauert eine Seite Minuten: die Antwort stueckweise holen und den Stand zeigen
        body.update(stream=True, stream_options={"include_usage": True})
    grund = ""
    for versuch in range(versuche):
        t0, u = time.time(), {}

        def merke(ergebnis, fehler=""):
            protokolliere("anfrage", modell=modell, versuch=versuch + 1, ergebnis=ergebnis, sek=round(time.time() - t0, 1),
                          ein=u.get("prompt_tokens", 0), aus=u.get("completion_tokens", 0), **({"grund": fehler[:200]} if fehler else {}))

        try:
            r = requests.post(url + "/chat/completions", json=body, headers=kopf, stream=body["stream"], timeout=7200 if lokal(modell) else 900)  # grosse lokale Modelle sind langsam
            if r.status_code in (401, 403):
                merke("zugriff", f"HTTP {r.status_code}")
                sys.exit(f"{modell}: Zugriff verweigert ({r.status_code}), Key unter Einstellungen pruefen")
            if kontingent and r.status_code in (402, 429, 503):
                merke("limit", f"HTTP {r.status_code}")
                voll += 1
                if voll == 2:
                    return None
                warte(65)  # koennte nur das Minutenlimit sein
                continue
            r.raise_for_status()
            # ein Dienst, der das stueckweise Senden nicht kann, antwortet wie gewohnt am Stueck
            antwort = stueckweise(r) if r.headers.get("Content-Type", "").startswith("text/event-stream") else r.json()
            u = antwort.get("usage") or {}  # nicht jeder Anbieter meldet Tokens
            verbrauch(modell, ein=u.get("prompt_tokens", 0), aus=u.get("completion_tokens", 0), sek=time.time() - t0)
            wahl = antwort["choices"][0]
            if wahl.get("finish_reason") == "length":
                merke("abgeschnitten")
                # OCR-Modelle bleiben manchmal in einer Wiederholung haengen: einmal mit Strafe dafuer neu
                if lokal(modell) and nur_text(modell) and "repeat_penalty" not in body and versuch + 1 < versuche:
                    body["repeat_penalty"] = 1.1
                    continue
                raise SeiteUnlesbar(f"{modell}: Antwort abgeschnitten")
            text = wahl["message"]["content"]
            gelesen = {"eintraege": [{"text": text.strip()}]} if nur_text(modell) else parse(text)
            merke("ok")
            return gelesen
        except SeiteUnlesbar:
            raise
        except (requests.RequestException, ValueError, KeyError) as e:
            merke("keine_verbindung" if isinstance(e, requests.ConnectionError)
                  else "zeitlimit" if isinstance(e, requests.Timeout)
                  else "dienstfehler" if isinstance(e, requests.HTTPError)
                  else "abgebrochen" if isinstance(e, requests.exceptions.ChunkedEncodingError) or str(e) == "Antwort brach ab"
                  else "unlesbar" if isinstance(e, (ValueError, KeyError))
                  else "keine_verbindung", str(e))
            print(f"    {modell} Versuch {versuch + 1}: {e}")
            grund = "keine Verbindung" if isinstance(e, requests.ConnectionError) else str(e)[:200]
            if versuch + 1 < versuche:
                warte(15 * 2 ** versuch)
        except Exception as e:  # "Anhalten" mitten in der Antwort, oder ein Fehler in diesem Programm
            merke("angehalten" if type(e).__name__ == "Abbruch" else "programmfehler", str(e))
            raise
    sys.exit(f"{modell} antwortet nicht (Kontingent leer?). Später neu starten, Fertiges bleibt erhalten. Grund: {grund}")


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


def unterschiede(a, b):
    """Zwei Lesungen wortweise: [1. Leser, None] wo nichts zu zeigen ist, sonst [1. Leser, 2. Leser] ("" = fehlt,
    True = nur markieren). Satzzeichen, Gross/klein und blosses Umstellen (Spalten anders herum gelesen) zaehlen nicht."""
    def woerter(text):
        liste = []  # [Text mit Leerraum danach, Vergleichsform]
        for t in re.findall(r"\S+\s*", re.sub(r"[¬=-][ \t]*\n\s*", "", text)):
            form = re.sub(r"[\W_]+", "", t.lower())
            if form or not liste:
                liste.append([t, form])
            else:
                liste[-1][0] += t
        return liste
    x, y = woerter(a), woerter(b)
    ops = difflib.SequenceMatcher(None, [w[1] for w in x], [w[1] for w in y], autojunk=False).get_opcodes()
    # umgestellt: mindestens zwei Woerter in Folge, die der andere nur an anderer Stelle hat
    offen_x = {i for art, i1, i2, _, _ in ops if art != "equal" for i in range(i1, i2)}
    offen_y = {j for art, _, _, j1, j2 in ops if art != "equal" for j in range(j1, j2)}
    weg_x, weg_y = set(), set()
    while True:
        fx = [w[1] if i in offen_x - weg_x else ("x", i) for i, w in enumerate(x)]
        fy = [w[1] if j in offen_y - weg_y else ("y", j) for j, w in enumerate(y)]
        m = difflib.SequenceMatcher(None, fx, fy, autojunk=False).find_longest_match()
        if m.size < 2:
            break
        weg_x.update(range(m.a, m.a + m.size))
        weg_y.update(range(m.b, m.b + m.size))
    # einzelne umgestellte Woerter erst ab 4 Zeichen (kurze Zahlen kommen zu oft zufaellig doppelt vor)
    frei = {}
    for j in sorted(offen_y - weg_y):
        frei.setdefault(y[j][1], []).append(j)
    for i in sorted(offen_x - weg_x):
        if len(x[i][1]) >= 4 and frei.get(x[i][1]):
            weg_x.add(i)
            weg_y.add(frei[x[i][1]].pop(0))
    # anders gelesen und an anderer Stelle: aehnliche Woerter gehoeren zusammen (Buchbinder / Buschbinder)
    paar = {}
    for i in sorted(offen_x - weg_x):
        rest = {y[j][1]: j for j in sorted(offen_y - weg_y, reverse=True) if len(y[j][1]) >= 4}
        nah = len(x[i][1]) >= 4 and difflib.get_close_matches(x[i][1], rest, 1, 0.75)
        if nah:
            paar[i] = y[rest[nah[0]]][0].strip()
            weg_y.add(rest[nah[0]])

    teile_ = []
    for art, i1, i2, j1, j2 in ops:
        if art == "equal":
            teile_.append(["".join(w[0] for w in x[i1:i2]), None])
            continue
        zwei = "".join(y[j][0] for j in range(j1, j2) if j not in weg_y).strip()
        # Art je Wort: None = nichts zeigen, "" = ohne Gegenstueck, sonst die Nummer des Worts mit Gegenstueck
        arten = lambda i: None if i in weg_x else i if i in paar else ""
        stuecke = [(art, "".join(x[i][0] for i in g)) for art, g in itertools.groupby(range(i1, i2), arten)]
        letztes = max((n for n, (art, _) in enumerate(stuecke) if art == ""), default=None)
        for n, (art, eins) in enumerate(stuecke):
            teile_.append([eins, None if art is None else paar[art] if art != "" else zwei if n == letztes or not zwei else True])
        if letztes is None and zwei:
            teile_.append(["", zwei])
    return teile_


def aehnlich(a, b):
    n = lambda s: " ".join(re.sub(r"[¬=-][ \t]*\n", "", s).lower().split())
    return difflib.SequenceMatcher(None, n(a), n(b), autojunk=False).ratio()


def unbestaetigt(text, zweit_text):
    """Woerter (ab 4 Buchstaben) aus text, die der Vergleichsleser nicht aehnlich gelesen hat."""
    w = lambda s: re.findall(r"[^\W\d_]{4,}", re.sub(r"[¬=-][ \t]*\n", "", s))
    andere = [x.lower() for x in w(zweit_text)]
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


def leser(buch, einzeln=False):
    """Wer dieses Buch liest, in der Reihenfolge der Durchgaenge. einzeln = eine Seite neu lesen, ohne Vergleich vorweg."""
    erster = wahl("leser1", LESER[0])
    zweiter = wahl("leser2", "auto")
    if zweiter == "auto":  # was der Vergleich fuer dieses Buch ergeben hat, sonst die Cloud
        ergebnis = einst.get("zweitleser", {}).get(buch, {})
        zweiter = ergebnis.get("modell")
        if ergebnis.get("keiner"):
            zweiter = None
        elif not zweiter and einzeln:  # nie ungefragt in die Cloud: die eigenen Pruefmodelle, lokale zuerst
            eigene = [m for m in kandidaten() if not gleiches_modell(m, erster) and (kandidaten_gewaehlt() or lokal(m))]
            zweiter = next((m for m in eigene if lokal(m)), eigene[0] if eigene else None)
        elif not zweiter or (nur_gratis and not kostenlos(zweiter)):
            zweiter = GRATIS[1] if nur_gratis else LESER[1]
    modelle = [erster] + ([zweiter] if zweiter else [])
    if nur_gratis:
        for m in modelle:
            if not kostenlos(m):
                sys.exit(f"{m} kann Geld kosten: Haken 'Nur kostenlos' entfernen oder unter Einstellungen aendern")
    return modelle


def modell_info(dienst, timeout=5):
    """[{id, bild, geladen, gb}] eines Dienstes; bild=None heisst unbekannt. Wirft ValueError mit Klartext."""
    try:
        url, kopf = zugang(dienst)
        if dienst == "lmstudio":  # nur LM Studio sagt, ob ein Modell Bilder liest und gerade geladen ist
            r = requests.get(url.removesuffix("/v1") + "/api/v1/models", headers=kopf, timeout=timeout)
            if r.ok and "models" in r.json():
                return [{"id": str(m["key"]), "bild": bool((m.get("capabilities") or {}).get("vision")),
                         "geladen": bool(m.get("loaded_instances")), "gb": round(m.get("size_bytes", 0) / 1e9, 1)}
                        for m in r.json()["models"] if m.get("type") == "llm"]
        r = requests.get(url + "/models", headers=kopf, timeout=timeout)
        r.raise_for_status()
        return [{"id": str(m["id"]), "bild": None, "geladen": False, "gb": 0} for m in r.json()["data"]]
    except requests.ConnectionError:
        raise ValueError(f"Keine Verbindung zu {adresse(dienst)}. Läuft der Server?")
    except requests.HTTPError as e:
        raise ValueError(f"Der Dienst lehnt die Anfrage ab (Fehler {e.response.status_code})")
    except (SystemExit, requests.RequestException, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"Keine Verbindung: {e}")


def eingerichtet():
    """Dienste, die jemand gespeichert, zugeordnet oder mit einem Key versehen hat."""
    rollen = [e for r in einst.get("rollen", {}).values() for e in (r, *r.get("ersatz", []))]
    mit_key = [d["id"] for d in dienste_liste() if d["key"]]
    return [d for d in alle_dienste() if d in {*einst.get("dienste", {}), *mit_key, *(e.get("dienst") for e in rollen)}]


def pruefung():
    """Die selbst zusammengestellten Teilnehmer beim 2. Leser; None = noch nie gewaehlt, dann gilt der Vorschlag."""
    return {"modelle": einst.get("pruefung", {}).get("modelle")}


def bekanntes_modell(m):
    dienst, _, name = m.partition(":")
    return m in (LESER[1], GRATIS[1]) or (dienst in alle_dienste() and bool(name))


def pruefung_speichern(q):
    modelle = q.get("modelle")
    if not isinstance(modelle, list) or not all(bekanntes_modell(str(m)) for m in modelle):
        raise ValueError("unbekanntes Modell: erst Dienst und Modell wählen")
    einst["pruefung"] = {"modelle": list(dict.fromkeys(map(str, modelle)))}
    einst.get("rollen", {}).pop("leser2", None)  # wer die Teilnehmer waehlt, will den Vergleich
    speichere_einst()


def moegliche_leser(kostenlos_nur=False, bekannt=None):
    """Alle, die als zweiter Leser in Frage kaemen: Bildmodelle der lokalen Dienste und die Cloud.
    Nie das Modell des ersten Lesers oder des Schiedsrichters: es wuerde sich selbst bestaetigen."""
    gefunden = []
    for d in eingerichtet():
        if lokal(d + ":"):
            try:
                modelle = bekannt[d] if bekannt and d in bekannt else modell_info(d)  # schon gefragt: nicht noch einmal warten
                gefunden += [f"{d}:{m['id']}" for m in modelle if m["bild"] is not False and "embed" not in m["id"]]
            except ValueError:
                pass
    gefunden.append(GRATIS[1] if kostenlos_nur else LESER[1])
    tabu = {wahl("leser1", LESER[0]), wahl("schiedsrichter", SCHIEDSRICHTER)}
    return [m for m in dict.fromkeys(gefunden) if m not in tabu]


def kandidaten():
    """Wer in diesem Lauf antritt: die eigene Liste, sonst der Vorschlag."""
    eigene = pruefung()["modelle"]
    alle = moegliche_leser(nur_gratis) if eigene is None else eigene
    return [m for m in alle if not nur_gratis or kostenlos(m)]


def kandidaten_gewaehlt():
    """Hat jemand Modelle eingetragen (auch wenn gerade keines davon antreten darf)?"""
    return bool(pruefung()["modelle"])


def gleiches_modell(a, b):
    return bool(a and b) and a.removeprefix("omniroute:") == b.removeprefix("omniroute:")


def zweitleser_festlegen(buch, modell):
    """modell="" verwirft das Ergebnis (naechster Lauf vergleicht neu), sonst liest dieses Modell das Buch."""
    if buch not in INFO:
        raise ValueError("unbekanntes Buch")
    if modell and not bekanntes_modell(modell):
        raise ValueError("Dieses Modell kann nicht 2. Leser sein")
    alle = einst.setdefault("zweitleser", {})
    if modell:
        alt = {k: v for k, v in alle.get(buch, {"kandidaten": [], "basis": ""}).items() if k not in ("offen", "keiner")}
        alle[buch] = {**alt, "modell": modell, "fest": True}
    else:
        alle.pop(buch, None)
    speichere_einst()


def proben_speichern(buch, seiten, entscheider):
    """Testseiten eines Buchs und wer nach dem Vergleich entscheidet. Ein frueheres Ergebnis verfaellt."""
    if buch not in INFO or not isinstance(seiten, list) or entscheider not in ("ich", "richter"):
        raise ValueError("unbekannte Anfrage")
    if not set(seiten) <= set(seitennamen(buch)):
        raise ValueError("unbekannte Seite")
    einst.setdefault("proben", {})[buch] = {"seiten": seiten, "entscheider": entscheider}
    einst.get("zweitleser", {}).pop(buch, None)
    speichere_einst()


def probenamen(buch, scans):
    """Die Testseiten: die ausgewaehlten, sonst die korrigierten, sonst die ersten drei des Laufs."""
    gewaehlt = einst.get("proben", {}).get(buch, {}).get("seiten")
    namen = gewaehlt or ([f.stem for f in sorted((AUS / buch / "korrekturen").glob("*.txt"))]
                         or [f"{s.stem}_{k}" for s in scans for k in teile(buch, s.name)])
    namen = [n for n in namen if (QUELLE / buch / f"{n.rsplit('_', 1)[0]}.jpg").exists()]
    return namen if gewaehlt else namen[:3]


def probe_scans(buch, scans):
    """Scans, die der 1. Leser vor dem Vergleich braucht, damit die Frage frueh kommt und nicht erst nach dem ganzen Buch."""
    if wahl("leser2", "auto") != "auto" or buch in einst.get("zweitleser", {}) or len(kandidaten()) < 2:
        return []
    staemme = {n.rsplit("_", 1)[0] for n in probenamen(buch, scans)}
    return [s for s in scans if s.stem in staemme]


def zweitleser_offen(buch):
    return wahl("leser2", "auto") == "auto" and bool(einst.get("zweitleser", {}).get(buch, {}).get("offen"))


def zweitleser_pruefen(buch, scans):
    """Die Teilnehmer lesen die Testseiten. Entscheidet der Mensch, wartet das Buch; sonst gewinnt, wer dem
    Massstab am naechsten kommt: Korrekturen, sonst die Lesung des Schiedsrichters, sonst die des 1. Lesers.
    Gibt eine Protokollzeile oder None."""
    if wahl("leser2", "auto") != "auto":
        return
    moeglich, alle, vorgabe = kandidaten(), einst.setdefault("zweitleser", {}), einst.get("proben", {}).get(buch, {})
    korrigiert = any((AUS / buch / "korrekturen").glob("*.txt"))
    alt = alle.get(buch)
    if alt and (alt.get("fest") or alt["kandidaten"] == moeglich
                and not (alt["basis"] == "1. Leser" and korrigiert and not vorgabe.get("seiten"))):
        return
    if not moeglich and kandidaten_gewaehlt():
        return  # nur bezahlte gewaehlt und "Nur kostenlos": diesmal liest die Gratis-Vorgabe, nichts merken
    if len(moeglich) < 2:  # nichts zu vergleichen
        alle[buch] = {"modell": moeglich[0] if moeglich else "", "kandidaten": moeglich, "basis": "1. Leser",
                      **({} if moeglich else {"keiner": True})}
        speichere_einst()
        return

    titel, profil = buch.split("/")[-1], INFO.get(buch, {}).get("profil", "kirchenbuch")
    selbst = vorgabe.get("entscheider") == "ich"
    richter = None if selbst else schiri()
    erster = wahl("leser1", LESER[0])

    def lies(m, name, scan, seite, bild, zweck):
        melde(schritt=3, text=f"{zweck} ({m})", buch=buch, seite=name, bild=bild)
        with wofuer(aufgabe="vergleich", buch=buch, seite=name):
            return klartext(frage_eins(m, prompt_fuer(buch, titel, profil, scan, seite), bild, versuche=1))

    seiten, soll, korr = [], {}, 0
    for name in probenamen(buch, scans):
        stamm, kurz = name.rsplit("_", 1)
        scan = QUELLE / buch / f"{stamm}.jpg"
        treffer = next(((s, b) for k, s, b in haelften(scan, teile(buch, scan.name)) if k == kurz), None)
        if not treffer:
            continue
        seite, bild = treffer
        seiten.append((name, scan.name, seite, bild))
        k, roh = korrektur(buch, name), AUS / buch / "roh" / f"{name}.0.json"
        try:
            if k.exists():
                soll[name], korr = k.read_text(encoding="utf-8"), korr + 1
                continue
            if richter:
                soll[name] = lies(richter, name, scan.name, seite, bild, "Schiedsrichter liest die Testseite")
                continue
        except (SystemExit, Exception) as e:  # ohne Schiedsrichter zaehlt die 1. Lesung
            print(f"    Testseite {name}: {e}")
        try:
            soll[name] = (klartext(json.loads(roh.read_text(encoding="utf-8"))) if roh.exists()
                          else lies(erster, name, scan.name, seite, bild, "1. Leser liest die Testseite"))
        except (SystemExit, Exception) as e:
            seiten.pop()
            print(f"    Testseite {name}: {e}")
    if not seiten:
        return

    punkte, ergebnisse = {}, []
    for m in moeglich:
        texte, start, fehler = {}, time.time(), ""
        for name, scan, seite, bild in seiten:
            try:
                texte[name] = lies(m, name, scan, seite, bild, "Testseite lesen")
            except (SystemExit, Exception) as e:  # dieser Teilnehmer faellt aus, die anderen zaehlen
                fehler = str(e)[:200]
                print(f"    Vergleich {m}: {e}")
                break
        if len(texte) == len(seiten):
            punkte[m] = sum(aehnlich(t, soll[n]) for n, t in texte.items()) / len(texte)
        ergebnisse.append({"modell": m, "punkte": punkte.get(m), "sek": round((time.time() - start) / max(len(texte), 1)),
                           "texte": texte, "fehler": fehler})
    basis = "Korrekturen" if korr == len(seiten) else "Schiedsrichter" if richter else "1. Leser"
    stand = {"kandidaten": moeglich, "basis": basis, "seiten": len(seiten), "soll": soll,
             "wann": time.strftime("%d.%m.%Y %H:%M"), "ergebnisse": ergebnisse}
    werte = ", ".join(f"{m} {p:.0%}" for m, p in sorted(punkte.items(), key=lambda x: -x[1]))
    if not punkte:
        alle[buch] = {**stand, "modell": "", "kandidaten": []}  # der naechste Lauf versucht es wieder
        zeile = f"{titel}: kein Teilnehmer konnte lesen, die Cloud liest"
    elif selbst and len(punkte) > 1:
        alle[buch] = {**stand, "modell": None, "offen": True}
        zeile = f"{titel}: Vergleich fertig, deine Wahl fehlt ({werte})"
    else:
        # wer selbst der Massstab war, gewinnt nicht gegen andere: er vergliche sich mit sich
        massstab = richter if basis == "Schiedsrichter" else erster if basis == "1. Leser" else None
        andere = [m for m in punkte if not gleiches_modell(m, massstab)]
        bester = max(andere or punkte, key=punkte.get)  # bei Gleichstand der erste der Liste
        alle[buch] = {**stand, "modell": bester}
        zeile = f"{titel}: 2. Leser {bester} (Vergleich mit {basis}, {len(seiten)} Seiten: {werte})"
    speichere_einst()
    return zeile


def modelltest(modell):
    """Ein Modell liest eine Seite; Zeit, Tokens, Text und Fehler bleiben fuer die Oberflaeche stehen."""
    buch, name = next(((k.parent.parent.relative_to(AUS).as_posix(), k.stem) for k in sorted(AUS.rglob("korrekturen/*.txt"))
                       if k.parent.parent.relative_to(AUS).as_posix() in INFO), (None, None))
    soll = korrektur(buch, name).read_text(encoding="utf-8") if buch else None
    buch = buch or next((b for b in BUECHER if seitennamen(b)), None)
    if buch is None:
        raise ValueError("Zum Testen braucht es mindestens einen Scan")
    name = name or seitennamen(buch)[0]
    stamm, kurz = name.rsplit("_", 1)
    scan = QUELLE / buch / f"{stamm}.jpg"
    seite, bild = next((s, b) for k, s, b in haelften(scan, teile(buch, scan.name)) if k == kurz)
    vorher = dict(verbrauch().get(modell, {}))
    melde(schritt=2, text=f"Test: {modell}", buch=buch, seite=name, bild=bild)
    start, text, fehler = time.time(), "", ""
    try:
        prompt = prompt_fuer(buch, buch.split("/")[-1], INFO[buch].get("profil", "kirchenbuch"), scan.name, seite)
        with wofuer(aufgabe="test", buch=buch, seite=name):
            text = klartext(frage_eins(modell, prompt, bild, versuche=1))
    except (SystemExit, Exception) as e:
        fehler = str(e)[:300]
    nachher = verbrauch().get(modell, {})
    einst.setdefault("tests", {})[modell] = {
        "sek": round(time.time() - start), "token": nachher.get("aus", 0) - vorher.get("aus", 0), "text": text[:4000], "fehler": fehler,
        "aehnlich": aehnlich(text, soll) if soll and text else None, "seite": f"{buch.split('/')[-1]} / {name}",
        "wann": time.strftime("%d.%m.%Y %H:%M")}
    speichere_einst()


def prompt_fuer(buch, titel, profil, scan, seite):
    text = SEITE_DOPPELT if teile(buch, scan) == "lr" else SEITE_EINZELN
    return PROMPTS[profil].format(buch=titel, seitentext=text.format(seite=seite)) + lexikon()


def schiri():
    """Der Schiedsrichter, oder None. Bei 'Nur kostenlos' nur ein kostenloser."""
    m = wahl("schiedsrichter", SCHIEDSRICHTER)
    return m if m and (not nur_gratis or kostenlos(m)) else None


def verarbeite(pfad, ordner=None, nur=None, bis=None, einzeln=False):
    """bis=n: nur die ersten n Lesungen holen (ein Durchgang), noch nichts abschliessen."""
    buch, titel = pfad.parent.relative_to(QUELLE).as_posix(), pfad.parent.name
    ordner = ordner or AUS / buch
    ordner.mkdir(parents=True, exist_ok=True)
    profil = INFO.get(buch, {}).get("profil", "kirchenbuch")
    modelle, richter = leser(buch, einzeln), schiri()
    uebersprungen = []
    for kurz, seite, bild in haelften(pfad, teile(buch, pfad.name)):
        name = f"{pfad.stem}_{kurz}"
        ziel = ordner / f"{name}.json"
        if ziel.exists() or nur not in (None, kurz):
            continue
        fehler = ordner / "fehler" / f"{name}.txt"
        ohne_zweiten = ""
        try:
            print(f"  {buch} {name}")
            info_ = dict(buch=buch, seite=name, bild=bild)
            prompt = prompt_fuer(buch, titel, profil, pfad.name, seite)
            lesungen = []
            for i, m in enumerate(modelle[:bis]):
                roh = ordner / "roh" / f"{name}.{i}.json"
                if not roh.exists():
                    melde(schritt=2 + i, text=f"{'Erste' if i == 0 else 'Zweite'} Lesung ({m})", **info_)
                    roh.parent.mkdir(exist_ok=True)
                    ohne = [x["modell"] for x in lesungen]
                    aufgabe = ("leser1", "leser2")[i]
                    try:
                        with wofuer(aufgabe=aufgabe, buch=buch, seite=name):
                            d = frage(m, prompt, bild, ohne=ohne, ersatz=ersatz(aufgabe))
                    except SeiteUnlesbar as e:
                        if i == 0:
                            raise
                        ohne_zweiten = str(e)  # die 1. Lesung steht: die Seite deshalb nicht verlieren
                        break
                    roh.write_text(json.dumps({"modell": m, **d}, ensure_ascii=False, indent=1), encoding="utf-8")
                lesungen.append(json.loads(roh.read_text(encoding="utf-8")))
            if bis is not None:
                continue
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
            zweit = lesungen[1]["modell"] if len(lesungen) > 1 else ""
            if zweit and (nur_text(zweit) or not richter):
                # OCR-Modelle lesen Spalten und Zahlen schlecht: Wortvergleich, Abweichungen nur markieren statt bezahlt nachfragen
                gesamt = fehlt = 0
                for e in d["eintraege"]:
                    offen, n = unbestaetigt(e.get("text", ""), klartext(lesungen[1]))
                    e["unsicher"] = list(e.get("unsicher") or []) + offen
                    gesamt, fehlt = gesamt + n, fehlt + len(offen)
                gleich, schwelle = 1 - fehlt / max(gesamt, 1), 0.5 if richter else 0
            if richter and gleich is not None and gleich < schwelle:
                melde(schritt=4, text="Schiedsrichter", **info_)
                with wofuer(aufgabe="schiedsrichter", buch=buch, seite=name):
                    d = frage(richter, prompt + "\n\nZwei Lesungen weichen ab. Entscheide anhand des Bildes; "
                              "wo du nicht sicher bist, trage das Wort in \"unsicher\" ein. "
                              "Angaben, die nur eine der beiden Lesungen hat, uebernimm, wenn sie auf dem Bild stehen.\nLesung A:\n" +
                              klartext(lesungen[0]) + "\n\nLesung B:\n" + klartext(lesungen[1]), bild, ersatz=ersatz("schiedsrichter"))
            melde(schritt=5, text="Plausibilitaet pruefen und speichern", **info_)
            warn = pruefe(d["eintraege"], titel)
            if ang:
                warn.append("Am Bildrand abgeschnitten: " + "; ".join(ang[:6]))
            if ohne_zweiten:
                warn.insert(0, f"Nur ein Leser, die 2. Lesung ging nicht ({ohne_zweiten})")
            if zweit and not richter:
                warn.insert(0, "Ohne Schiedsrichter gelesen: markierte Woerter selbst pruefen")
            d.update(quelle=str(pfad), seite=seite, uebereinstimmung=gleich, warnungen=warn,
                     modelle=[x["modell"] for x in lesungen])
            d.pop("modell", None)
            original = Image.open(io.BytesIO(bild))
            rest, pdf = schriftseiten(f"{buch} / {name}", d, warn), io.BytesIO()
            original.save(pdf, "PDF", save_all=True, append_images=rest, resolution=150)
            with sperre(buch):
                schreibe(ordner / f"{name}.txt", klartext(d))
                schreibe(ordner / f"{name}.pdf", pdf.getvalue())
                schreibe(ordner / f"{name}.md",
                         f"# {buch} / {name}\n\n{klartext(d)}\n\n## Pruefhinweise\n" + "\n".join("- " + w for w in warn))
                schreibe(ziel, json.dumps(d, ensure_ascii=False, indent=1))  # zuletzt = fertig
            fehler.unlink(missing_ok=True)
        except SeiteUnlesbar as e:  # nur diese Seite fehlt; sie bleibt sichtbar und wird beim naechsten Lauf wieder versucht
            fehler.parent.mkdir(exist_ok=True)
            fehler.write_text(str(e), encoding="utf-8")
            uebersprungen.append((name, str(e)))
    return uebersprungen


def korrigiere(buch, name):
    with sperre(buch):
        _korrigiere(buch, name)


def _korrigiere(buch, name):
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
    pdf = io.BytesIO()
    Image.open(io.BytesIO(bild)).save(pdf, "PDF", save_all=True, resolution=150,
                                      append_images=schriftseiten(f"{buch} / {name} (korrigiert)", blatt, []))
    schreibe(ziel.with_suffix(".pdf"), pdf.getvalue())
    schreibe(ziel.with_suffix(".md"), f"# {buch} / {name} (korrigiert)\n\n{text}")
    schreibe(ziel, json.dumps(d, ensure_ascii=False, indent=1))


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
    schreibe(ziel, bytes(pdf))


def _csv(pfad, kopf, zeilen):
    zelle = lambda v: "'" + v if str(v).startswith(("=", "+", "-", "@")) else v  # keine Excel-Formeln
    f = io.StringIO(newline="")
    w = csv.writer(f, delimiter=";")
    w.writerow(kopf)
    w.writerows([zelle(v) for v in z] for z in zeilen)
    schreibe(pfad, f.getvalue().encode("utf-8-sig"))


def gesamt(buch, pdf=False):
    with sperre(buch):
        return _gesamt(buch, pdf)


def _gesamt(buch, pdf):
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
    schreibe(ziel / "buch.md", f"# {buch}\n{kopf}\n" + "".join(
        f"\n## Seite {nummer.get(n, '?')} ({n})\n\n{text(d)}\n" for n, d in seiten))
    schreibe(ziel / "buch.jsonl", "\n".join(json.dumps({"seite": n, "lfd": nummer.get(n), **d}, ensure_ascii=False) for n, d in seiten))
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
    global protokolliere, verbrauch
    echt_protokoll, protokolliere = protokolliere, lambda art, **kw: None
    # stueckweise Antwort: zusammensetzen und mitzaehlen
    global zaehle
    stand, alt = [], zaehle
    zaehle = lambda n, s: stand.append(n)
    zeilen = [b'data: {"choices":[{"delta":{"content":"Anna "}}]}', b"", b'data: {"choices":[{"delta":{"content":"Meyer"},"finish_reason":"stop"}]}',
              b'data: {"choices":[],"usage":{"completion_tokens":2}}', b"data: [DONE]"]
    a = stueckweise(type("R", (), {"iter_lines": lambda self: iter(zeilen)})())
    zaehle = alt
    assert a["choices"][0]["message"]["content"] == "Anna Meyer" and a["usage"]["completion_tokens"] == 2 and stand == [0, 1, 2], (a, stand)
    # LM Studio: fremdes Modell entladen, eigenes mit genug Kontext laden, ein geladenes in Ruhe lassen
    echt, gerufen = (requests.get, requests.post), []
    class A:
        def __init__(self, d): self.d = d
        def raise_for_status(self): pass
        def json(self): return self.d
    stand = {"models": [{"type": "llm", "key": "alt", "loaded_instances": [{"id": "alt", "config": {"context_length": 4096}}]},
                        {"type": "llm", "key": "neu", "max_context_length": 8000, "loaded_instances": []}]}
    requests.get = lambda url, **kw: A(stand)
    requests.post = lambda url, json, **kw: gerufen.append((url.rsplit("/", 1)[1], json)) or A({})
    try:
        lmstudio_laden("neu", "http://x/v1", {})
        assert gerufen == [("unload", {"instance_id": "alt"}), ("load", {"model": "neu", "context_length": 8000})], gerufen
        stand["models"][1]["loaded_instances"] = [{"id": "neu", "config": {"context_length": 8000}}]
        gerufen.clear()
        lmstudio_laden("neu", "http://x/v1", {})
        assert not gerufen
    finally:
        requests.get, requests.post = echt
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
    merke, alt_einst = dict(einst), speichere_einst
    globals()["speichere_einst"] = lambda: None
    einst.clear()
    dienst_speichern("openai", "", "geheim")
    assert schluessel("openai") == "geheim" and "geheim" not in json.dumps(dienste_liste())
    dienst_speichern("openai", "", "")  # leer = behalten
    assert schluessel("openai") == "geheim"
    dienst_speichern("openai", "http://boese.example/v1", "")
    assert schluessel("openai") == ""  # nie an eine neue Adresse
    rollen_speichern({"leser1": {"dienst": "lmstudio", "modell": "ocr", "nurtext": True}, "leser2": {"dienst": "keiner"}})
    assert leser("x") == ["lmstudio:ocr"] and nur_text("lmstudio:ocr") and kostenlos("lmstudio:ocr") and not kostenlos("openai:x")
    # "Neu lesen" ohne festgelegten 2. Leser: ein Pruefmodell (lokal zuerst), nie ungefragt die Cloud
    del einst["rollen"]["leser2"]
    einst["pruefung"] = {"modelle": ["lmstudio:ocr", "openai:x", "lmstudio:zwei"]}
    assert leser("x", einzeln=True) == ["lmstudio:ocr", "lmstudio:zwei"] and leser("x")[1] == LESER[1]
    einst["pruefung"] = {"modelle": ["lmstudio:ocr"]}
    assert leser("x", einzeln=True) == ["lmstudio:ocr"]
    del einst["pruefung"]
    rollen_speichern({"leser1": {"dienst": "lmstudio", "modell": "ocr", "nurtext": True}, "leser2": {"dienst": "keiner"}})
    neu = dienst_speichern("", "http://pc2:8080/v1", "k", "Zweiter PC", True)
    assert lokal(neu + ":m") and adresse(neu) == "http://pc2:8080/v1" and schluessel(neu) == "k"
    rollen_speichern({"leser1": {"dienst": neu, "modell": "m"}})
    rollen_speichern({"leser1": {"dienst": neu, "modell": "m", "ersatz": [{"dienst": "lmstudio", "modell": "n"}]}})
    assert ersatz("leser1") == ["lmstudio:n"]
    echt2, verbraucht = frage_eins, neu + ":m"
    frage_eins = lambda m, p, b, kontingent=False: None if m == verbraucht else {"eintraege": []}
    assert frage(verbraucht, "", b"", ersatz=ersatz("leser1"))["modell"] == "lmstudio:n"
    frage_eins = echt2
    _leer.clear()
    # Protokoll: jede Anfrage mit ihrem Ausgang, mit dem Zweck, fuer den sie gestellt wurde
    gemerkt, echt3 = [], (protokolliere, verbrauch, requests.post)
    protokolliere = lambda art, **kw: gemerkt.append({**getattr(_wofuer, "felder", {}), **kw})
    verbrauch = lambda *a, **kw: {}
    for ende, inhalt in (("stop", '{"eintraege": []}'), ("length", ""), ("stop", "kein JSON")):
        antwort = {"choices": [{"finish_reason": ende, "message": {"content": inhalt}}]}
        requests.post = lambda url, **kw: type("R", (), {"status_code": 200, "headers": {}, "json": lambda s: antwort,
                                                         "raise_for_status": lambda s: None})()
        try:
            with wofuer(aufgabe="leser1"):
                frage_eins(neu + ":m", "", b"", versuche=1)
        except (SystemExit, SeiteUnlesbar):
            pass
    # OCR-Modell in einer Wiederholung: zweiter Versuch mit Strafe dafuer
    koerper = []

    def schleife(url, json, **kw):
        koerper.append(dict(json))
        d = {"choices": [{"finish_reason": "stop" if "repeat_penalty" in json else "length", "message": {"content": "Anna"}}]}
        return type("R", (), {"status_code": 200, "headers": {}, "json": lambda s: d, "raise_for_status": lambda s: None})()

    protokolliere, requests.post = lambda art, **kw: None, schleife
    assert frage_eins(neu + ":ocr", "", b"")["eintraege"] == [{"text": "Anna"}]
    assert [k.get("repeat_penalty") for k in koerper] == [None, 1.1] and koerper[0]["max_tokens"] == 4000, koerper
    assert koerper[0]["temperature"] == 0.2 and "reasoning_effort" not in koerper[0], koerper
    protokolliere, verbrauch, requests.post = echt3
    assert [(g["ergebnis"], g["aufgabe"]) for g in gemerkt] == [("ok", "leser1"), ("abgeschnitten", "leser1"), ("unlesbar", "leser1")], gemerkt
    dienst_entfernen(neu)
    assert neu not in alle_dienste() and not einst["rollen"]
    einst.clear()
    einst.update(merke)
    globals()["speichere_einst"] = alt_einst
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
    protokolliere = echt_protokoll
    u = unterschiede("Anna Meyer, getauft\nden 3 May", "anna Meier getauft den 3 May 1801")
    assert [(a.strip(), b) for a, b in u] == [("Anna", None), ("Meyer,", "Meier"), ("getauft\nden 3 May", None), ("", "1801")], u
    u = unterschiede("Nr 8 Maerz 17 Kirchhatten Anna Buchbinder Witwe", "Nr 8 Anna Buschbinder Witwe Maerz 17 Kirchhatten")
    assert [(a.strip(), b) for a, b in u if b is not None] == [("Buchbinder", "Buschbinder")], u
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
