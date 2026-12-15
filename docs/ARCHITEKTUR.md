# Technik

## 1. Bausteine
`app/kb.py` (Lauf, Prompts, KI-Aufrufe), `app/schlichtung.py` (Abweichungen), `app/gui.py` + `gui.html` (Server, Oberfläche),
`app/register.py`, `app/ablage.py` (Suche, Tags), `app/auswertung.py`, `app/messen.py`, `app/konten.py`,
`app/hochladen.py`, `app/mcp.py`. Keine Datenbank: je Seite Dateien im Ausgabeordner.

## 2. Ablauf je Seite
1. Schnitt in Hälften oder ganze Doppelseite, höchstens 2400 px (3400), JPEG 88.
2. 1. und 2. Leser unabhängig, gespeichert in `roh/`. Passt eine Antwort nicht in `max_tokens`, wird die Seite in
   zwei überlappenden Streifen gelesen (Warnhinweis an der Seite).
3. Python vergleicht. Unter 0,92 Ähnlichkeit (OCR-Leser: unter 50 % bestätigter Wörter) entscheidet der Schiedsrichter.
4. Er bekommt nur die nummerierten Abweichungen mit Umgebung und dem Bild; Python setzt die Antwort in die 1. Lesung ein.
   Offene Stellen bleiben in `unsicher`. Die ganze Seite schreibt er nur noch, wenn mehr als 35 % der Wörter strittig
   sind oder die Lesungen verschieden viele Einträge haben (nicht bei OCR-Lesern).
5. Plausibilität, dann `txt`, `md`, `pdf`, `json`. Korrekturen liegen getrennt und werden nie überschrieben.

## 3. Anbindung
`POST {url}/chat/completions` (OpenAI-Format) für OmniRoute, LM Studio, Ollama und direkte Keys. Bild als data-URL,
`max_tokens` 16000 (lokal 30000, lokale OCR 4000). 429 ohne Ersatzmodell: Pause nach `Retry-After`, höchstens 6 Stunden je Anfrage.
Kein Prompt-Caching (ob OmniRoute es weiterreicht, ist offen; der gemeinsame Text ist klein, das Bild je Seite neu).

`max_tokens` wird nicht je Seite berechnet: Bezahlt wird die erzeugte Ausgabe, nicht die Obergrenze, und eine zu knappe
Grenze kostet eine zweite Lesung.

## 4. Modelle
Je Aufgabe unter „Einstellungen“ wählbar, mit Ersatz. Die fest eingetragenen Ketten `GRATIS` und `ABO` stehen oben in
`kb.py`; ob alle IDs bei OmniRoute noch existieren, ist nicht geprüft.

## 5. Schalter
In `einstellungen.json` unter `"optionen"` (keine Oberfläche dafür):

| Schalter | Standard | Wirkung |
|---|---|---|
| `schiedsrichter` | `"abweichungen"` | `"ganz"` = früheres Verhalten |
| `voll_ab` | 0.35 | ab diesem Anteil doch die ganze Seite |
| `zahlen_pruefen` | false | Schiedsrichter auch bei einigen Lesungen mit abweichenden Zahlen (mehr Anfragen) |
| `eskalation` | "" | `"dienst:modell"` für Stellen, die offen bleiben |
| `schrifthinweise` | true | Hinweise zur Schrift im Prompt |
| `kompakt` | true | leere Felder weglassen |
| `lexikon` | 50 | Namen im Prompt, 0 = keine |
| `kante`, `kontrast`, `schaerfen` | 2400, false, false | Bildvorbereitung |
| `denken` | {} | `reasoning_effort` je Aufgabe, z. B. `{"leser1": "low"}`; ob OmniRoute es annimmt, ist ungeprüft |
| `getrennt`, `auszug_modell` | false, "" | erst abschreiben, dann Angaben ohne Bild auslesen |

## 6. Mehrfacherkennung: was gemessen ist
Offline an den gespeicherten Lesungen (14.12.2026, keine neuen Anfragen), Buch 1964–2004, 317 Seiten:
244 gehen an den Schiedsrichter. Davon nutzen 163 den neuen Weg, 67 fallen wegen über 35 % Abweichung zurück,
14 wegen verschiedener Einteilung. Im Mittel (Median) 22 strittige Stellen; die Frage ist rund 3.100 Zeichen lang,
die ganze Seite als JSON rund 3.200. Gespart wird also an der Antwort (nur Entscheidungen statt Seite), nicht an der
Eingabe. **Wie viele Tokens das sind und ob die Qualität hält, ist nicht gemessen.**

Buch 1726–1800: Mit Bildmodell als 2. Leser nutzen nur 2 von 11 Schiedsrichter-Seiten den neuen Weg.
Der Prompt ist durch Schrifthinweise und Lesarten länger geworden (Vorlage 811 Zeichen, jetzt rund 1.420).

## 7. Lexikon
Namen und Orte aus korrigierten Seiten desselben Ortsordners (aus `personen`/`orte` und von Hand berichtigte
großgeschriebene Wörter), nach Häufigkeit, höchstens 50, als Anhaltspunkt bezeichnet.

## 8. Skills
`.claude/skills/`: historical-handwriting, german-church-records, python-project-architecture, ocr-computer-vision,
llm-evaluation, historical-name-matching. Sie wirken nur beim Entwickeln mit Claude Code.
Geprüfte fremde Skills: anthropics/skills (nur `claude-api` nützlich, in Claude Code schon vorhanden),
appautomaton/document-SKILLs (OCR mit Tesseract, für Kurrent ungeeignet), 46ki75/skills (archiviert). Nichts installiert.

## 9. Neuen Skill anlegen
Ordner `.claude/skills/<name>/` mit `SKILL.md` (Kopf `name`, `description`: wann benutzen) und kurzen Regeln;
Langes nach `references/`, mit Quellen und getrennt nach belegt und vermutet.

## 10. Referenzdaten pflegen
Seiten in der Oberfläche korrigieren; das ist die Referenz. Gemischt wählen: gute und schlechte, mehrere Schreiber und
Jahrzehnte, viele Namen und Zahlen. Alternativ Textdateien `<Ordner>/<Buch>/<Seite>.txt` und `--referenz <Ordner>`.

## 11. Tests

    python app/kb.py selbsttest
    python app/messen.py selbsttest
    python app/layout_detector.py selbsttest
    python test.py

## 12. Messen
Im Container: `python messen.py bestand`. Neue Variante:
`python messen.py lauf --variante v.json --nach /config/messung --ja` mit z. B. `{"optionen": {"schiedsrichter": "ganz"}}`.
Ergebnis in `bericht.json`: CER, WER, Namen, Zahlen, Anfragen, Tokens, Zeit, Tokens je richtigem Wort.
**Bisher gibt es keine Messergebnisse zur Qualität**, weil noch keine geprüften Seiten vorliegen.

## 13. Layout-Erkennung (in Arbeit, noch nicht im Lesepfad)
`app/bild.py` (OpenCV-Import an einer Stelle, Laden grosser Scans verkleinert) und `app/layout_detector.py`
(`erkenne(pfad)` -> Typ, Falz, Spalten, Ueberschrift, Randnotizen, Konfidenz). Nichts davon wird beim Lesen benutzt:
`kb.haelften` schneidet weiter fest 57/43. Ohne OpenCV antwortet `erkenne` mit Typ "unklar".
Kommandozeile: `python app/layout_detector.py <Scan oder Ordner> --bilder <Ordner>` schreibt Kontrollbilder.
Stand und bekannte Grenzen: `docs/LAYOUT_PHASE2.md`. Plan und Risiken: `docs/LAYOUT_PHASE1.md`.
