# Layout-Erkennung – Phase 2: Bildverarbeitung (Stand 15.12.2026)

## Was neu ist
- `requirements.txt`: `opencv-python-headless==5.1.0.95` (freigegeben). Wheel für Python 3.12 (Image) ist vorhanden; das Image selbst wurde hier **nicht gebaut** (kein Docker-Dienst im Container), das macht die CI.
- `app/bild.py`: zentraler OpenCV-Import (`cv2 = None` ohne OpenCV), `lade_grau` (JPEG gleich verkleinert dekodiert), Umwandlung Pillow ⇄ OpenCV (Graustufen und BGR-Farbe).
- `app/layout_detector.py`: `erkenne(pfad)`, `pruefe_spalten`, `pruefe_layout`, `selbsttest`, Kommandozeile mit Kontrollbildern.
- `selbsttest` ist in `CLAUDE.md`, `docs/ARCHITEKTUR.md` und `.github/workflows/pruefen.yml` aufgenommen.
- **Nicht angefasst:** `kb.py`, `gui.py`, `register.py`, `ablage.py`, `mcp.py`, `messen.py`. Das Lesen schneidet weiter fest 57/43; nichts ruft den Detektor auf.

## Ergebnis von `erkenne`
`typ` (einspaltig_einzel, zweispaltig_einzel, einspaltig_doppel, zweispaltig_doppel, unregelmaessig, leer, unklar), `konfidenz` 0–1, `grund` (Textliste), `falz` {x, breite}, `merkmale` (ueberschrift, randnotizen), `bild` (Maße, Helligkeit, Kontrast, Schärfe), je Seite `spalten` [{x1,x2}], `randnotizen`, `ueberschrift` {y1,y2,ueber_spalten}, `text` (Kasten), `schraeg_grad`. Alle Koordinaten normiert (0–1) auf das ganze Bild; das Original bleibt unverändert. Fehler und fehlendes OpenCV geben „unklar“ mit Grund zurück, nie eine Ausnahme.

## Verfahren (kurz)
Analyse auf ≤ 1600 px langer Kante · lokale Schwelle gegen Papiertönung/Wasserzeichen, Rauschen geglättet, große und winzige Flächen entfernt · Falz = tiefste Senke der Tintendichte in 36–64 % · je Seite Schräglage schätzen (nur zur Analyse), Textbereich ohne dunkle oder fast leere Randstreifen · Spaltengasse = Gipfel in „Anteil der Zeilenstreifen ohne Strich“, nur wenn deutlich über Zufall (3 Standardabweichungen, mindestens 0,22) · schmaler Block neben breiter Spalte = Tabelle (`unregelmaessig`, nicht trennen) · Randnotiz nur mit klarer Gasse, nicht dunkler als die Seite · Überschrift = Zeilen, die durch die Gasse laufen, oder abgesetzter erster Block.

## Messung an den 13 Beispielscans (ohne Modelle, ohne Kosten)
Zeit 0,2–0,4 s je Scan, Spitzen-Arbeitsspeicher ca. 110 MB (48-Megapixel-Scans; heute lädt `haelften` je Aufruf ~140 MB). Falz in allen 13 gefunden.

| Scan | Typ | Konf. | Anmerkung (nach Sichtung des Kontrollbilds, sonst „nicht gesichtet“) |
|---|---|---|---|
| 0005, 0011, 0022 | einspaltig_doppel | 0,7–0,9 | 0011 gesichtet: richtig |
| 0006, 0014, 0021 | unregelmaessig | 0,6 | 0006 gesichtet: Registertabelle (schmaler Nr./Datum-Block + Text) richtig erkannt, Überschrift richtig |
| 0009 | zweispaltig_doppel | 0,7 | gesichtet: vier Spalten, richtig; Buchrücken wird ignoriert |
| 0020 | unregelmaessig | 0,5 | gesichtet: rechte Seite 3-spaltige Tabelle richtig; linke Seite als eine Spalte (Tabellenlinien dort nicht getrennt) |
| 0016 | unklar | 0,45 | gesichtet: fast leere Seite, rechts kurze Tabelle; bewusst „unklar“ |
| 0029 | unregelmaessig | 0,45 | gesichtet: rechte Seite 2 Spalten richtig; linke Seite zweispaltig, aber nicht erkannt (Gasse knapp unter der Schwelle, deshalb „unklar“-nahe Konfidenz) |
| 0019, 0033, 0034 | unklar/unregelmaessig | 0,45–0,68 | 0033 gesichtet: Randstreifen links wird als Spalte mitgenommen (0,00–0,12); 0034 nicht eindeutig |

**Was das heißt:** Zweispaltige Seiten mit klarer Gasse und Registertabellen erkennt der Detektor, einspaltige Briefseiten auch. Dichte, einander überlappende Handschrift (0033, 0034, linke Seite 0029) bleibt unsicher; dort sagt er „unklar“ oder „unregelmaessig“ statt zu raten. Das ist gewollt: für diese Fälle sind Phase 3 (KI) und die manuelle Korrektur (Phase 6) da. Die Trefferquote ist **nicht** statistisch belegt: 13 Scans, nur ein Teil davon von mir mit den Kontrollbildern verglichen, keine geprüften Sollwerte. Schwellen (0,22 Prominenz, 0,3 Tabellenanteil, 0,8 Helligkeit) sind Erfahrungswerte aus diesen Scans und den gezeichneten Testseiten; vor einer Verdrahtung in den Lesepfad sollten sie an mehr Seiten geprüft werden.

## Selbsttest (gezeichnete Seiten, ~1 s)
ein-/zweispaltig, ungleiche Spalten, Doppelseite ein-/zweispaltig mit Falz, Überschrift, Randnotiz, 2° schief, leer, Tabelle, drei Spalten, starkes Rauschen (nie sicher falsch), kaputte/fehlende Datei, 48-Megapixel-artig großes Bild, ohne OpenCV, Koordinatenprüfung (Überlappung, außerhalb, zu schmal, NaN, keine Zahlen).

## Bekannte Grenzen
- Schräglage wird nur für die Analyse ausgeglichen; Spaltenkoordinaten sind für stark schräge Seiten ungefähr (Phase 4 braucht Rand).
- Mehrere Spalten pro Seite werden nur bis zwei Ebenen gesucht; Tabellen mit vielen Spalten gelten als `unregelmaessig`.
- Randstreifen neben dem Buch (heller Hintergrund mit Wasserzeichen) kann als Spalte durchrutschen (0033).
- Nur JPEG wird verkleinert dekodiert; andere Formate werden voll geladen und dann verkleinert.
- Das Verfahren ist nur an 13 Scans eines Archivs gesehen (Wasserzeichen „ELKIO-A“). Andere Scanner/Archive können andere Schwellen brauchen.

## Prüfen
    python app/layout_detector.py selbsttest
    python app/layout_detector.py <Ordner mit Scans> --bilder <Ausgabeordner>

Alle vier bisherigen Prüfungen (`kb.py`, `messen.py`, `layout_detector.py`, `test.py` mit `libarchive-tools`) laufen durch.
