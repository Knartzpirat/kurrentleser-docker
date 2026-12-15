# Kurrentrixx

Liest alte Handschriften (Kirchenbücher) mit KI. Sprache im Code und in der Oberfläche: Deutsch.

## Regeln
- Von Hand gemachte Korrekturen (`korrekturen/`) werden nie überschrieben.
- Die KI-Ausgabe behält ihre JSON-Felder: Suche, Statistik, CSV, PDF und MCP lesen sie.
- Keine Keys, Zugangsdaten oder Seitentexte in Logs (`protokoll.jsonl`).
- Keine Datenbank, keine neuen Abhängigkeiten ohne Not (`requests`, `pillow`).
- Token und Kosten nie schätzen und als Messwert ausgeben; Fehlendes ist „nicht verfügbar“, nicht 0.
- Scans und Abschriften bleiben lokal. Läufe mit echten Modellen vorher absprechen.
- Jeder Stand auf `main`, der die Tests besteht, wird als Image veröffentlicht und kann auf Unraid landen.

## Prüfen (kostet nichts)

    python app/kb.py selbsttest
    python app/messen.py selbsttest
    python app/layout_detector.py selbsttest
    python test.py

Änderungen am Lesen (Prompt, Bild, Modell) zusätzlich mit `app/messen.py` gegen geprüfte Seiten messen.

## Wo was steht
`docs/ARCHITEKTUR.md` (Ablauf, Modelle, Optionen, Messen), `.claude/skills/` (Fachwissen beim Entwickeln).
Die lesende KI sieht die Skills nicht; was sie wissen soll, steht in den Prompts in `app/kb.py`.
