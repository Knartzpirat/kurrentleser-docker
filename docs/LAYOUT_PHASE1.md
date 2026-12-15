# Layout-Erkennung – Phase 1: Bestandsaufnahme

Stand: 15.12.2026, Branch `claude/confident-dijkstra-gymob5`. Es wurde kein Quellcode geändert; diese Datei ist das Einzige, was neu ist.
Alle Angaben stammen aus dem Code (Zeilennummern beziehen sich auf den Stand `4bb01bf`). Nichts wurde mit echten Scans oder Modellen ausprobiert.

## 1. Tatsächliche Architektur

- Python 3.12 (Dockerfile), nur `requests` und `pillow` (`requirements.txt`). Keine Datenbank, keine Tests mit Framework.
- `app/kb.py` (1866 Z.): Lauf, Prompts, KI-Aufrufe, Schnitt (`haelften`), Zusammenführen, Gesamtdateien.
- `app/register.py`: `register.json` im Ausgabeordner; je Buch `scans` (Name+Größe), `profil`, `doppelt` ({Scan: bool}), `regel`.
- `app/gui.py` (819 Z.) = HTTP-Server + Lauforganisation; `app/gui.html` = eine Datei, Oberfläche.
- `schlichtung.py` (Abweichungen/Schiedsrichter), `ablage.py` (Suche, Tags, Vorschaubilder), `auswertung.py`, `messen.py`, `mcp.py`, `konten.py`, `hochladen.py`.
- Es gibt keinen „Job“: Arbeitseinheit ist **Buch → Scan → Hälfte** (`<Scan>_l`, `_r`, `_e`). Fortschritt steckt allein in Dateien.

## 2. Datenfluss heute (je Scan)

1. `register.abgleich` (bei jedem Abgleich): ordnet Eingangsordner den Ausgaben zu und ruft je neuem Scan `doppelseite(datei)` auf: Querformat (Breite > 1,15 × Höhe) **und** Helligkeitssprung ≥ 15 in den mittleren 40–60 % (Falz) → `doppelt[scan] = True`. Ergebnis wird im Register gemerkt; erneut geprüft nur, wenn `REGEL` hochgezählt wird (dann werden zerschnittene Ergebnisse per `versioniere` beiseitegelegt, außer es gibt Korrekturen).
2. `kb.teile(buch, scan)` → `"lr"` oder `"e"`.
3. `kb.haelften(pfad, teile)` (kb.py:684): `convert("RGB")`, bei `lr` **fester Schnitt** links 0–57 %, rechts 43–100 %, `thumbnail(2400)` (ganze Doppelseite „e“ im Querformat 3400), optional Kontrast/Schärfen, JPEG 88 → Bytes.
4. `kb.verarbeite(pfad, bis=…)` (kb.py:1303): je Hälfte Prompt (`SEITE_DOPPELT`/`SEITE_EINZELN`), Leser 1 und 2 unabhängig, gespeichert in `roh/<name>.<i>.json`; ein halb geschriebenes `roh` wird verworfen und neu gelesen (`lesung_laden`).
5. Abschluss: Ähnlichkeit (`aehnlich`), unter 0,92 → Schiedsrichter (`schlichte`: nur strittige Stellen über `schlichtung`, sonst ganze Seite). Dann `pruefe`, schreibt `.txt/.pdf/.md` und zuletzt `.json` (**`<name>.json` existiert = Seite fertig**; das ist die Wiederaufnahme-Logik, siehe `gui.offene`).
6. Meldet ein Leser `angeschnitten` (Text läuft über den Schnitt), wird die Seite als ganze Doppelseite neu ausgewertet (`register.ganz_lesen`, Rekursion in `verarbeite`).
7. GUI-Lauf (`gui.lies_buch`): Durchgänge „Vorbereiten“ (ruft `haelften` nur zur Prüfung auf), 1. Lesung aller Seiten, 2. Lesung, Abschluss; bis zu `KL_PARALLEL` (3) Threads, lokale Modelle eine Seite nach der anderen.

**Spalten kennt der Code nicht.** Weder Prompt noch Schnitt behandeln Spalten; zweispaltige Hälften gehen als Ganzes an die Leser. Einzige Spur: `unterschiede()` toleriert umgestellte Wörter („Spalten anders herum gelesen“).

## 3. Alle Aufrufstellen der Seitenaufteilung

`haelften` bzw. `teile` werden an 15 Stellen benutzt – jede müsste dasselbe Bild bekommen, das gelesen wurde:

| Datei | Zweck |
|---|---|
| kb.py:1311 `verarbeite` | Lesen (Hauptweg) |
| kb.py:1427 `_korrigiere` | **PDF nach Handkorrektur neu erzeugen** (schneidet erneut!) |
| kb.py:1006/1451 `probenamen`/`seitennamen` | Seitennamen aus `teile` |
| kb.py:1057, 1153, 1185 | Zweitleser-Prüfung, Urteil, Modelltest |
| gui.py:171 `offene` | welche Scans noch offen sind (aus `teile`) |
| gui.py:233 `vorbereiten` | Vorabprüfung |
| gui.py:634 `/probebild`, :652 `/scan` | Bild in der Oberfläche |
| mcp.py:129 `_scan` | Bild für KI-Assistenten |
| ablage.py:159 `mini` | Vorschau: **eigene Kopie der 0,57/0,43-Konstanten** |
| messen.py:65, 114 | baut `kb.INFO` selbst nach (zweite Stelle, die das Registerformat kennt) |

## 4. Abgleich mit der geplanten Architektur

| To-do | Wirklichkeit | Folge |
|---|---|---|
| `register.py` „Seitenaufteilung“ | `doppelseite()` entscheidet nur *ob*, nicht *wo*; der Schnitt steht fest in `haelften` und ein zweites Mal in `ablage.mini` | Layout-Daten müssen an einer Stelle liegen, beide Aufrufer lesen sie |
| „Job“-Daten | gibt es nicht | Layout je Scan, im Register oder neben den Ergebnissen speichern |
| „Datenbankstruktur“ | keine DB; `register.json` + Dateien | Neues Feld ergänzen, alte Bücher müssen unverändert weiterlaufen |
| Spalten getrennt an Leser 1/2 | Ergebnisse, Korrekturen, Suche, Tags, MCP, PDF hängen an `<scan>_<l\|r\|e>` | Spalten dürfen **keine neuen Seitennamen** bekommen; sie bleiben Teile einer Hälfte (Lesungen je Spalte zusammenführen, ein JSON je Hälfte) |
| Umgebungsvariablen `LAYOUT_AI_*` | Dienste liegen in `einstellungen.json` (Dienst `lmstudio`, Adresse einstellbar); Env nur für feste Ordner/OmniRoute | Doppelte Konfiguration vermeiden: Env als Vorgabe, Adresse/Modell des Dienstes `lmstudio` mitbenutzen. Unraid-Vorlage `unraid/kurrentrixx.xml` bräuchte die Variablen |
| Schiedsrichter „weiterhin“ | bekommt ein Bild + Abweichungen; vergleicht Einträge **nach Index** (`len(a)==len(b)`) | Zusammengeführte Spalten müssen eine konsistente Eintragsliste ergeben, sonst fällt jede Seite in den teuren „ganz“-Weg |

## 5. Technische Risiken und Konflikte

**Hoch**

1. **Bereits gelesene Bücher.** Ändert sich der Schnitt, passt das Bild in `/scan`, `_korrigiere` (PDF) und `mini` nicht mehr zu dem, was gelesen wurde, und „Neu scannen“ vergleicht Äpfel mit Birnen. Layout-Modus muss je Scan gespeichert und für schon fertige Seiten auf „alt“ (57/43) festgeschrieben werden. Sonst Konflikt mit Produktprinzip 1 und Regel 2.
2. **LM Studio verdrängt sich selbst.** `kb.lmstudio_laden` entlädt vor jedem Lese-Aufruf *alle anderen* LLMs und lädt das Lesemodell mit 32 768 Kontext. Ein Qwen3-VL-Layoutaufruf auf demselben Rechner würde den Leser entladen (und umgekehrt) → Lade-Pingpong, Minuten pro Aufruf. Entweder Qwen3-VL ist das Lesemodell, oder das Layout muss je Buch **vor** dem Lesen gebündelt laufen (passt zu den vorhandenen Durchgängen). Der Layoutclient darf `lmstudio_laden` nicht aufrufen.
3. **Keine Messgrundlage.** `docs/ARCHITEKTUR.md` §12: „Bisher gibt es keine Messergebnisse zur Qualität, weil noch keine geprüften Seiten vorliegen.“ `CLAUDE.md` verlangt Messung bei jeder Änderung am Bild. Ohne geprüfte zweispaltige Seiten lässt sich weder „besser“ noch „keine Regression“ belegen. Echte Scans sind privat und nicht im Repo; Läufe mit echten Modellen müssen abgesprochen werden.
4. **Neue Abhängigkeit.** `CLAUDE.md`: „keine neuen Abhängigkeiten ohne Not“. OpenCV braucht Ihre ausdrückliche Freigabe. Der Wheel `opencv-python-headless` (hier geprüft: 63,7 MB, zieht numpy) lässt sich laden; das Image wächst um grob 100+ MB. Vieles (Projektionsprofile, Falz, Spaltenlücken) geht auch mit Pillow + numpy; wirklich OpenCV-typisch sind Schräglage, Konturen/morphologische Filter, Zeilenerkennung.

**Mittel**

5. **Mehrfach-Aufrufe:** `haelften` wird je Scan 4–5× aufgerufen (Vorbereiten, 1., 2. Lesung, Abschluss, Anzeige), 3 Threads parallel, jedes Mal voller RGB-Decode. Layout-Erkennung braucht einen Zwischenspeicher (kein erneutes Rechnen/KI-Aufruf), nicht erst in Phase 9.
6. **Kontingent:** Gratis-Modelle ~20 Anfragen/Tag (`GRATIS_LIMIT`). Zwei Spalten × zwei Leser verdoppeln die Anfragen je Seite; bei 429 pausiert der Lauf bis zu 6 h.
7. **Rohdateien:** `auswertung`, `gui.lesungen`, `messen` lesen `roh/<name>.*.json` als *Lesungen*. Spaltenrohdaten dürfen nicht als `roh/<name>.0.c1.json` abgelegt werden (würden als eigene Lesung gezählt); eigener Unterordner nötig, den `versioniere`/`ablegen` mitnehmen müssen (sie globben nur `roh/<name>.*`).
8. **Überschrift/Nummern:** das JSON hat *ein* Feld `ueberschrift` je Seite und `nr` je Eintrag; je Spalte gelesen entstehen doppelte Überschriften und Nummernläufe. „Nicht doppelt übernehmen“ braucht eine Regel (z. B. Überschrift nur aus dem Kopfbereich).
9. **Regel-Aufwertung:** `REGEL` hochzählen stuft *alle* Scans neu ein und versioniert zerschnittene Ergebnisse. Für Layout besser ein eigener Schlüssel als diese Regel zu überladen.
10. **Berechtigungen:** neue Endpunkte (Layout ansehen/ändern) müssen in `MITGLIED_DARF`/`NUR_ADMIN_LESEN` eingeordnet werden; Ändern nur Admin.
11. **Zwei Stellen kennen das Registerformat** (`gui`/`kb.INFO` und `messen.buecher`): neues Feld sonst nur halb sichtbar.
12. **JSON-Ausgabe von Qwen3-VL:** Prüfung auf Schemaausgabe bei LM Studio (`response_format`) ist unverifiziert; Antworten so oder so streng validieren (Bereich 0–1, Mindestbreite, keine Überlappung). Qwen3-VL gibt Koordinaten gelegentlich in eigener Skalierung (z. B. 0–1000) aus – im Prompt festlegen und prüfen.
13. **Logs:** nur Koordinaten/Konfidenz protokollieren, keine Seitentexte (`CLAUDE.md`).

**Niedrig**

14. Python-Version: Dockerfile 3.12, Sandbox 3.13 (OpenCV-Wheel ist abi3, kein Problem).
15. Datenschutz/Netz: Scans gehen nur an die LAN-Adresse; die URL-Prüfung in `dienst_speichern` akzeptiert `http://192.168.x.x:1234/v1`. Dass LM Studio nur im LAN lauscht, stellt LM Studio/Router ein, nicht Kurrentrixx.

## 6. Ausgangsstand der Prüfungen

- `python app/kb.py selbsttest` → ok
- `python app/messen.py selbsttest` → ok
- `python test.py` → bricht in diesem Container im 7z-Upload-Test ab (`bsdtar` fehlt; im Dockerfile ist `libarchive-tools` installiert, CI läuft im Image). Das ist Umgebung, kein Codefehler. Vor Phase 2 sollte der Rest von `test.py` einmal vollständig laufen (Installation von `libarchive-tools` im Container nötig – ich habe dort noch nichts installiert).

## 7. Fehlende Informationen

- Genaue Qwen3-VL-Variante/Quantisierung und ob sie zugleich als Leser dient.
- Echte Beispielscans (oder ein Testsatz) je Layouttyp; geprüfte Korrekturen zum Messen.
- Gibt es zweispaltige Bücher unter den schon gelesenen? (Dann Punkt 1 akut.)
- Maximale Scangröße (Pixel/MB) und RAM des Unraid-Containers.
- Soll die Spaltentrennung nur Bilder trennen (ein Ergebnis je Hälfte) oder auch in den Prompt eingehen („Spalte 1 von 2“)?
- Wo soll die manuelle Korrektur wohnen: je Scan im Buchordner (wandert mit dem Ergebnis)?

## 8. Implementierungsplan Phase 2 (nach Freigabe)

Ziel: Erkennung als reines, getestetes Modul; **noch keine Verdrahtung in die Lesepfade**, damit alles Bisherige unverändert bleibt.

1. **Abhängigkeit** (nur nach Ihrer Zustimmung): `opencv-python-headless` mit fester Version in `requirements.txt`; `Dockerfile` bleibt, Imagegröße notieren. Falls Sie keine neue Abhängigkeit wollen: Pillow+numpy-Variante (Alternative, siehe Risiko 4).
2. **`app/bild.py`** (kleines Hilfsmodul, zentraler OpenCV-Import): Pillow ↔ NumPy/OpenCV, Graustufen, Verkleinern zum Analysieren (z. B. lange Kante ≤ 1600, JPEG-`draft` nutzt Pillow wie `doppelseite`), damit Scans nicht voll als Array im Speicher stehen. Importfehler führt zu `None`, nicht zum Absturz (Rückfall auf bisherigen Schnitt).
3. **`app/layout_detector.py`**: `erkenne(pfad) -> dict` mit Layouttyp, normierten Spalten-/Überschrift-/Randbereichen, Konfidenz, `grund`. Schritte: Maße/Seitenverhältnis, Helligkeit/Kontrast, Falz (bestehende `register.doppelseite` als Vergleich, nicht ersetzen), Binarisierung (Otsu/adaptiv), Schräglage schätzen (nur für die Analyse, Original unberührt), Vertikal-/Horizontalprofile geglättet, Lücken als Spaltengrenzen, Mindestbreite und keine Überlappung, Kopfbereich (Überschrift) und schmale Randstreifen getrennt, Seitenränder. Unsicher/leer → Typ `unklar`, Konfidenz niedrig.
4. **Reine Funktionen für Geometrie** (`normiere`, `pruefe_spalten`) – dieselben Prüfungen später für die KI-Antwort in Phase 3.
5. **Nichts in `kb.py`/`gui.py`/`register.py` ändern.** Nur ein `selbsttest()` im neuen Modul, eingebunden in die bestehenden Prüfaufrufe (kleiner Zusatz in `kb.selbsttest` oder eigener Aufruf in `test.py`/CI) mit **synthetischen** Seiten (ein-/zweispaltig, Doppelseite, Überschrift, Randnotiz, schief, leer, verrauscht).
6. **Messung:** kleines Skript, das `erkenne` auf einen frei wählbaren Scanordner laufen lässt und Typ, Spalten, Zeit und Speicher je Scan ausgibt (ohne Modelle, kostet nichts), damit Sie es lokal an echten Seiten prüfen können, bevor Phase 3–5 beginnen.
7. **Prüfen:** `kb.py selbsttest`, `messen.py selbsttest`, `test.py` (mit `libarchive-tools`) – alle müssen wie heute bestehen; Dokumentation in `docs/ARCHITEKTUR.md` ergänzen.

Aufwand grob: Hilfsmodul + Detektor + Tests; die Spalten-/Überschrift-Heuristik ist der unsichere Teil und lässt sich erst mit echten Scans einstellen.

## 9. Nachtrag nach den Antworten des Betreibers (15.12.2026)

**Angaben:** Lokal läuft nur LightOnOCR-3-1B-Historic-German-Handwriting (andere Modelle lieferten kaum Ergebnisse). Leser 1 = LightOnOCR, Leser 2 = Claude Sonnet 5.5, Schiedsrichter = Claude Opus. Bereits gelesene Bücher sollen neu verarbeitet werden können und über einen Versionsstand wiederherstellbar sein.

**Folgen aus dem Code (nicht gemessen):**
- LightOnOCR ist ein reiner OCR-Leser (`nur_text`): bekommt nur das Bild und liefert *einen* Eintrag mit dem ganzen Text (kb.py:662). Ist er Leser 1, gilt er als Ergebnis (`d = lesungen[0]`), und der günstige Weg „nur Abweichungen“ greift nicht (1 Eintrag gegen viele, `schlichte`): der Schiedsrichter schreibt die ganze Seite. Der Zweig „OCR als 2. Leser“ ist für die jetzige Reihenfolge nicht gebaut. Das gehört vor Phase 5 geklärt.
- OCR-Leser lesen Spalten schlecht (Kommentar kb.py:1354). Spaltenbilder helfen genau hier; gleichzeitig sinkt dadurch vermutlich die Zahl der Schiedsrichter-Fälle (Lesereihenfolge). Beides ist zu messen.
- Qwen3-VL liefert laut Betreiber kaum Ergebnisse; Layout-KI (Phase 3) ist dadurch voraussichtlich nur Zugabe und standardmäßig aus. Läuft nur ein Modell in LM Studio, würde ein zweites Modell das Lesemodell verdrängen (`lmstudio_laden`).
- **Versionsstand gibt es teilweise:** `register.versioniere` und `gui.ablegen` legen Alt-Fassungen unter `versionen/<seite>/<zeit>-<grund>/` ab, „Neu scannen“ schreibt nach `neu/` und `gui._entscheide` übernimmt oder verwirft. **Es gibt aber kein Zurückholen** einer Version, und `versioniere` lässt Seiten mit Handkorrektur liegen. Neu zu bauen: Wiederherstellen (aktuelle Fassung zuerst als „ersetzt“ ablegen, dann gewählte zurückkopieren, Korrekturen unberührt), Neuverarbeitung je Buch über `neu/` mit Vergleich, und je Scan der Layout-Stand („alt“ 57/43 oder „auto“ plus Version), damit Bild, PDF und Vorschau zur gelesenen Fassung passen.

**Beispielbilder (13 Scans, privat, nur im Sitzungsordner, nicht im Repo):**
- 6584–7828 × 3608–6176 px (bis ~48 MP, 8–14 MB). `haelften` dekodiert aktuell voll in RGB (~140 MB je Scan, 3 parallel); die Analyse muss verkleinert laden (`draft`).
- Alle 13 stuft `doppelseite()` als Doppelseite ein. Der Falz liegt nicht immer in der Mitte (ca. 49 % bis 54 %, Buchrücken/Hintergrund links bei den breiten Aufnahmen); fester 57/43-Schnitt schneidet dort zufällig passend, ist aber nicht abgesichert.
- Störungen für Profile/Schwellen: diagonales Wasserzeichen „ELKIO-A“, Siegel/Stempel, Finger/Daumenhalter, schwarze Ränder, Seitenzahlen in den Ecken.
- Typen: zweispaltig je Seite (Bild_0009, 0034 u. a. = vier Spalten je Scan), einspaltige Akten (0005, 0011), fast leere Seiten mit Kopfzeile (0016).
