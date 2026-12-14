---
name: llm-evaluation
description: Messen von Lesequalität, Tokens und Prompts. Verwenden, bevor eine Änderung am Lesen als Verbesserung gilt.
---

# Messen

1. Referenz: mindestens 30 von Hand geprüfte Seiten, verschiedene Bücher und Schwierigkeiten.
2. `python messen.py bestand` misst vorhandene Ergebnisse (kostenlos).
3. `python messen.py lauf --variante v.json --ja` liest neu; verbraucht echte Anfragen, vorher fragen.
4. Verbesserung heißt: CER, WER, Namen und Zahlen nicht schlechter. Erst dann zählen Tokens je richtigem Wort.
5. Unter 30 Seiten oder bei kleinen Unterschieden: kein Schluss.

Mehr in `references/notizen.md`.
