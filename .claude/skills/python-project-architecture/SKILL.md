---
name: python-project-architecture
description: Aufbau und Änderungsregeln dieses Python-Projekts. Verwenden vor Änderungen an app/.
---

# Aufbau

- `kb.py` Lauf und KI-Aufrufe, `schlichtung.py` Abweichungen, `gui.py` Server, `auswertung.py` Zahlen, `messen.py` Messen.
- Standardbibliothek, `requests`, `pillow`. Keine neue Abhängigkeit für ein paar Zeilen.
- Dateien immer über `kb.schreibe` (atomar) und unter `kb.sperre(buch)`.
- Neue Schalter des Lesens in `kb.OPTIONEN`; Standard so, dass alte Ergebnisordner weiter lesbar sind.
- Neue Logik bekommt einen assert im Selbsttest. Alle drei Prüfungen aus `CLAUDE.md` vor dem Commit.

Mehr in `references/notizen.md`.
