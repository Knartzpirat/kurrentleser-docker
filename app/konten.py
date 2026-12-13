"""Konten, Anmeldung und Einladungen. Alles in konten.json im Einstellungsordner; Passwoerter und Schluessel nur gehasht."""
import hashlib, json, os, re, secrets, smtplib, ssl, threading, time
from email.message import EmailMessage

ROLLEN = ("admin", "mitglied")
MIN_PASSWORT = 12
SITZUNG_TAGE, EINLADUNG_TAGE = 30, 7
RESET_STUNDEN, RESET_PAUSE = 24, 300
_zuletzt_vergessen = {}  # Name -> Zeit, gegen Mail-Fluten

_datei = None
_daten = {}
_schloss = threading.RLock()
_bremse = threading.Lock()
einrichtungscode = ""  # nur solange es noch kein Konto gibt


def lade(ordner):
    global _datei, _daten, einrichtungscode
    _datei = ordner / "konten.json"
    _daten = {"benutzer": {}, "einladungen": {}, "sitzungen": {}, "smtp": {}}
    if _datei.exists():
        _daten.update(json.loads(_datei.read_text(encoding="utf-8")))
    einrichtungscode = "" if _daten["benutzer"] else secrets.token_hex(4)


def _speichere():
    jetzt = time.time()
    for art in ("sitzungen", "einladungen"):
        _daten[art] = {k: v for k, v in _daten[art].items() if v["bis"] > jetzt}
    neu = _datei.with_suffix(".neu")
    neu.touch(mode=0o600)
    neu.write_text(json.dumps(_daten, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(neu, _datei)


def _kurz(geheim):
    return hashlib.sha256(geheim.encode()).hexdigest()


def _hash(passwort, salz):
    return hashlib.scrypt(passwort.encode(), salt=bytes.fromhex(salz), n=2**14, r=8, p=1).hex()


def _ablehnen(text):
    """Fehlversuche nacheinander und langsam, gegen Durchprobieren."""
    with _bremse:
        time.sleep(1)
    raise ValueError(text)


def _pruefe_name(name):
    name = str(name).strip()
    if not re.fullmatch(r"[\w .\-]{2,40}", name):
        raise ValueError("Name: 2 bis 40 Zeichen (Buchstaben, Ziffern, Leerzeichen, Punkt, Bindestrich)")
    return name


def _finde(name):
    return next((n for n in _daten["benutzer"] if n.casefold() == str(name).strip().casefold()), None)


def _neues_konto(name, passwort, rolle, email, hochladen=False):
    if len(str(passwort)) < MIN_PASSWORT:
        raise ValueError(f"Passwort: mindestens {MIN_PASSWORT} Zeichen")
    if _finde(name):
        raise ValueError("diesen Namen gibt es schon")
    salz = secrets.token_hex(16)
    _daten["benutzer"][name] = {"rolle": rolle, "email": email, "salz": salz, "hash": _hash(str(passwort), salz),
                                "hochladen": hochladen}


def _sitzung(name):
    sid = secrets.token_urlsafe(32)
    _daten["sitzungen"][_kurz(sid)] = {"name": name, "bis": time.time() + SITZUNG_TAGE * 86400}
    _speichere()
    return sid


def einrichten(code, name, passwort):
    """Erstes Konto = Admin. Der Code steht nur im Protokoll des Containers."""
    global einrichtungscode
    with _schloss:
        if _daten["benutzer"]:
            raise ValueError("schon eingerichtet, bitte anmelden")
        if not secrets.compare_digest(str(code).strip().lower().encode(), einrichtungscode.encode()):
            _ablehnen("Einrichtungscode stimmt nicht")
        name = _pruefe_name(name)
        _neues_konto(name, passwort, "admin", "")
        einrichtungscode = ""
        return _sitzung(name)


def anmelden(name, passwort):
    echt = _finde(name)
    b = _daten["benutzer"].get(echt)
    # auch ohne Treffer hashen, damit die Antwortzeit keine Namen verraet
    h = _hash(str(passwort), b["salz"] if b else "00")
    if not b or not secrets.compare_digest(h, b["hash"]):
        _ablehnen("Name oder Passwort stimmt nicht")
    with _schloss:
        return _sitzung(echt)


def abmelden(sid):
    with _schloss:
        _daten["sitzungen"].pop(_kurz(sid), None)
        _speichere()


def wer(sid):
    with _schloss:
        s = _daten["sitzungen"].get(_kurz(sid)) if sid else None
        b = s and s["bis"] > time.time() and _daten["benutzer"].get(s["name"])
        return {"name": s["name"], "rolle": b["rolle"],
                "hochladen": b["rolle"] == "admin" or bool(b.get("hochladen"))} if b else None


def passwort_aendern(name, alt, neu):
    b = _daten["benutzer"][name]
    if not secrets.compare_digest(_hash(str(alt), b["salz"]), b["hash"]):
        _ablehnen("altes Passwort stimmt nicht")
    if len(str(neu)) < MIN_PASSWORT:
        raise ValueError(f"Passwort: mindestens {MIN_PASSWORT} Zeichen")
    with _schloss:
        b["salz"] = secrets.token_hex(16)
        b["hash"] = _hash(str(neu), b["salz"])
        _daten["sitzungen"] = {k: v for k, v in _daten["sitzungen"].items() if v["name"] != name}
        return _sitzung(name)  # andere Geraete werden abgemeldet


def liste():
    with _schloss:
        jetzt, smtp = time.time(), _daten["smtp"]
        return {
            "benutzer": [{"name": n, "rolle": b["rolle"], "email": b["email"], "hochladen": bool(b.get("hochladen"))}
                         for n, b in _daten["benutzer"].items()],
            "einladungen": [{"name": e["name"], "rolle": e["rolle"], "email": e["email"],
                             "bis": time.strftime("%d.%m.%Y", time.localtime(e["bis"]))}
                            for e in _daten["einladungen"].values() if e["bis"] > jetzt and not e.get("reset")],
            "smtp": {**{k: smtp.get(k, "") for k in ("host", "port", "benutzer", "absender")},
                     "passwort_gesetzt": bool(smtp.get("passwort"))},
        }


def _pruefe_mail(email):
    email = str(email).strip()
    if email and not re.fullmatch(r"[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+", email):
        raise ValueError("E-Mail-Adresse sieht nicht richtig aus")
    return email


def _merke_adresse(adresse):
    """Die Adresse fuer Links in Mails kommt nur vom Admin, nie aus einer Anfrage ohne Anmeldung."""
    if not re.fullmatch(r"https?://[A-Za-z0-9.\-_]+(:\d{1,5})?", adresse):
        raise ValueError("unbekannte Adresse der Oberflaeche")
    _daten["adresse"] = adresse


def aendern(alt, von, name, email, rolle):
    """Admin aendert ein Konto. Gibt den neuen Namen zurueck."""
    name, email = _pruefe_name(name), _pruefe_mail(email)
    if rolle not in ROLLEN:
        raise ValueError("unbekannte Rolle")
    with _schloss:
        if alt not in _daten["benutzer"]:
            raise ValueError("unbekanntes Konto")
        if _finde(name) not in (None, alt) or any(e["name"].casefold() == name.casefold() != alt.casefold()
                                                  for e in _daten["einladungen"].values()):
            raise ValueError("diesen Namen gibt es schon")
        if alt == von and rolle != _daten["benutzer"][alt]["rolle"]:
            raise ValueError("die eigene Rolle kann man nicht aendern")  # so bleibt immer ein Admin
        b = _daten["benutzer"].pop(alt)
        if email != b["email"]:  # offene Links gingen an die alte Adresse
            _daten["einladungen"] = {k: v for k, v in _daten["einladungen"].items() if v["name"] != alt}
        b.update(email=email, rolle=rolle)
        _daten["benutzer"][name] = b
        for art in ("sitzungen", "einladungen"):
            for v in _daten[art].values():
                if v["name"] == alt:
                    v["name"] = name
        _speichere()
    return name


def _reset_link(name):
    """Neuer Einmal-Link zum Passwortsetzen; ein frueherer wird ungueltig. Nur mit _schloss aufrufen."""
    token = secrets.token_urlsafe(32)
    _daten["einladungen"] = {k: v for k, v in _daten["einladungen"].items() if v["name"] != name}
    _daten["einladungen"][_kurz(token)] = {"name": name, "reset": True, "bis": time.time() + RESET_STUNDEN * 3600}
    _speichere()
    return f"{_daten['adresse']}/#einladung={token}"


def _reset_mail(smtp, name, email, link):
    sende_mail(smtp, email, "Neues Passwort fuer Kurrentrixx",
               f"Hallo {name},\n\nvergib hier ein neues Passwort:\n{link}\n\n"
               f"Der Link gilt {RESET_STUNDEN} Stunden und nur einmal. Hast du das nicht angefordert, ignoriere die Mail.\n")


def zuruecksetzen(name, adresse):
    """Vom Admin: Link zum Weitergeben, per Mail wenn moeglich. Das alte Passwort gilt, bis der Link benutzt ist."""
    with _schloss:
        if name not in _daten["benutzer"]:
            raise ValueError("unbekanntes Konto")
        _merke_adresse(adresse)
        link, email, smtp = _reset_link(name), _daten["benutzer"][name]["email"], dict(_daten["smtp"])
    ergebnis = {"link": link, "gesendet": False, "fehler": ""}
    if email and smtp.get("host"):
        try:
            _reset_mail(smtp, name, email, link)
            ergebnis["gesendet"] = True
        except (OSError, smtplib.SMTPException) as e:
            ergebnis["fehler"] = f"Mail nicht verschickt: {e}"
    return ergebnis


def vergessen(wer):
    """Ohne Anmeldung: Name oder Mailadresse. Die Antwort verraet nie, ob es das Konto gibt; gemailt wird im Hintergrund."""
    wer = str(wer).strip().casefold()
    with _bremse:
        time.sleep(1)

    def arbeit():
        with _schloss:
            smtp = dict(_daten["smtp"])
            if not (wer and smtp.get("host") and _daten.get("adresse")):
                return
            post = []
            for name, b in _daten["benutzer"].items():
                if b["email"] and wer in (name.casefold(), b["email"].casefold()) and time.time() - _zuletzt_vergessen.get(name, 0) > RESET_PAUSE:
                    _zuletzt_vergessen[name] = time.time()
                    post.append((name, b["email"]))
            post = [(name, email, _reset_link(name)) for name, email in post]
        for name, email, link in post:
            try:
                _reset_mail(smtp, name, email, link)
            except (OSError, smtplib.SMTPException) as e:
                print(f"Passwort-Mail nicht verschickt: {e}", flush=True)

    faden = threading.Thread(target=arbeit, daemon=True)
    faden.start()
    return faden


def einladen(name, email, rolle, adresse, hochladen=False):
    """Einmal-Link zum Passwortsetzen; per Mail, wenn ein Postausgang eingetragen ist."""
    name, email = _pruefe_name(name), _pruefe_mail(email)
    if rolle not in ROLLEN:
        raise ValueError("unbekannte Rolle")
    with _schloss:
        _merke_adresse(adresse)
    token = secrets.token_urlsafe(32)
    with _schloss:
        if _finde(name):
            raise ValueError("diesen Namen gibt es schon")
        _daten["einladungen"] = {k: v for k, v in _daten["einladungen"].items() if v["name"].casefold() != name.casefold()}
        _daten["einladungen"][_kurz(token)] = {"name": name, "rolle": rolle, "email": email, "hochladen": hochladen,
                                               "bis": time.time() + EINLADUNG_TAGE * 86400}
        _speichere()
        smtp = dict(_daten["smtp"])
    # hinter # landet der Schluessel in keinem Server- oder Proxy-Protokoll
    link = f"{adresse}/#einladung={token}"
    ergebnis = {"link": link, "gesendet": False, "fehler": ""}
    if email and smtp.get("host"):
        try:
            sende_mail(smtp, email, "Einladung zu Kurrentrixx",
                       f"Hallo {name},\n\ndu bist zu Kurrentrixx eingeladen. Vergib dein Passwort hier:\n{link}\n\n"
                       f"Der Link gilt {EINLADUNG_TAGE} Tage und nur einmal.\n")
            ergebnis["gesendet"] = True
        except (OSError, smtplib.SMTPException) as e:
            ergebnis["fehler"] = f"Mail nicht verschickt: {e}"
    return ergebnis


def sende_mail(smtp, an, betreff, text):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = smtp["absender"], an, betreff
    m.set_content(text)
    kontext, port = ssl.create_default_context(), int(smtp["port"])
    if port == 465:
        s = smtplib.SMTP_SSL(smtp["host"], port, timeout=20, context=kontext)
    else:
        s = smtplib.SMTP(smtp["host"], port, timeout=20)
    with s:
        if port != 465:
            s.starttls(context=kontext)  # ohne Verschluesselung wird nichts verschickt
        if smtp.get("benutzer"):
            s.login(smtp["benutzer"], smtp.get("passwort", ""))
        s.send_message(m)


def testmail(an):
    """Probe des gespeicherten Postausgangs; der Grund eines Fehlschlags geht an den Admin zurueck."""
    an = _pruefe_mail(an)
    if not an:
        raise ValueError("wohin soll die Testmail gehen?")
    with _schloss:
        smtp = dict(_daten["smtp"])
    if not smtp.get("host"):
        raise ValueError("erst den Postausgang speichern")
    try:
        sende_mail(smtp, an, "Testmail von Kurrentrixx", "Diese Mail zeigt, dass der Postausgang von Kurrentrixx funktioniert.\n")
    except smtplib.SMTPAuthenticationError:
        raise ValueError("der Mailserver lehnt Benutzername oder Passwort ab")
    except (OSError, smtplib.SMTPException) as e:  # SMTPException ist ein OSError, ssl.SSLError auch
        raise ValueError(f"nicht gesendet: {e}")


def smtp_speichern(q):
    with _schloss:
        if q.get("adresse"):
            _merke_adresse(str(q["adresse"]))
        host = str(q.get("host", "")).strip()
        if not host:
            _daten["smtp"] = {}
            return _speichere()
        port = str(q.get("port", "")).strip() or "587"
        absender = str(q.get("absender", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9.\-]+", host) or not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError("Server oder Port ungueltig")
        if "@" not in absender or "\n" in absender or "\r" in absender:
            raise ValueError("Absenderadresse fehlt")
        alt = _daten["smtp"]
        # leeres Passwortfeld behaelt das alte, aber nie fuer einen anderen Server
        passwort = str(q.get("passwort", "")) or (alt.get("passwort", "") if alt.get("host") == host else "")
        _daten["smtp"] = {"host": host, "port": port, "benutzer": str(q.get("benutzer", "")).strip(),
                          "passwort": passwort, "absender": absender}
        _speichere()


def einladung(token):
    with _schloss:
        e = _daten["einladungen"].get(_kurz(str(token)))
        if not e or e["bis"] < time.time():
            _ablehnen("diese Einladung ist abgelaufen oder schon benutzt")
        return e


def annehmen(token, passwort):
    with _schloss:
        e = einladung(token)
        if e.get("reset"):
            b = _daten["benutzer"].get(e["name"])
            if not b:
                raise ValueError("dieses Konto gibt es nicht mehr")
            if len(str(passwort)) < MIN_PASSWORT:
                raise ValueError(f"Passwort: mindestens {MIN_PASSWORT} Zeichen")
            b["salz"] = secrets.token_hex(16)
            b["hash"] = _hash(str(passwort), b["salz"])
            _daten["sitzungen"] = {k: v for k, v in _daten["sitzungen"].items() if v["name"] != e["name"]}
        else:
            _neues_konto(e["name"], passwort, e["rolle"], e["email"], e.get("hochladen", False))
        del _daten["einladungen"][_kurz(str(token))]
        return _sitzung(e["name"])


def recht_hochladen(name, an):
    with _schloss:
        if name not in _daten["benutzer"]:
            raise ValueError("unbekanntes Konto")
        _daten["benutzer"][name]["hochladen"] = bool(an)
        _speichere()


def entfernen(name, von):
    """Konto oder offene Einladung loeschen. Korrekturen behalten den Namen."""
    with _schloss:
        if name == von:
            raise ValueError("das eigene Konto kann man nicht entfernen")
        _daten["benutzer"].pop(name, None)
        for art in ("sitzungen", "einladungen"):
            _daten[art] = {k: v for k, v in _daten[art].items() if v["name"] != name}
        _speichere()
