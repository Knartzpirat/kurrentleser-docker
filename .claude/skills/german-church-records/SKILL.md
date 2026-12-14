---
name: german-church-records
description: Deutsche Kirchenbücher und genealogische Angaben. Verwenden beim Ändern der Felder, der Plausibilitätsprüfung oder der Extraktion.
---

# Kirchenbücher

- Eintragsarten: Taufe, Trauung, Tod, Ehestiftung, Register. Jede hat andere Daten (Geburt/Taufe, Tod/Begräbnis).
- Daten nur in ein Feld schreiben, wenn sie dastehen; `JJJJ-MM-TT`, sonst leer.
- Latein bleibt Latein im Text. Nichts übersetzen.
- Rollen (Vater, Mutter, Pate, Zeuge, Ehepartner) nur, wenn der Eintrag sie nennt.
- Plausibilität warnt, ändert aber nie den Text (`kb.pruefe`).

Mehr in `references/notizen.md`.
