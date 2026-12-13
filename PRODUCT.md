# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Familien- und Ortsforscher, die alte handschriftliche Kirchenbücher auswerten: der Betreiber selbst und auch fremde
Forscher, die Kurrentrixx bei sich installieren. Sie arbeiten am PC-Bildschirm, lesen lange am Stück und brauchen
große, gut lesbare Schrift. Nicht jeder von ihnen kennt oder nutzt OmniRoute.

## Product Purpose

In erster Linie alte Schriften wieder lesbar machen und die Lesung korrigieren. Dazu das Gelesene verwalten, eigene
Notizen anlegen und es für die weitere Forschung aufbereiten, etwa damit eine andere KI darin nach Personen suchen
kann. Erfolg heißt: ein Eintrag lässt sich lesen, prüfen, berichtigen und mit seiner Quelle weiterverwenden.

## Positioning

Zwei Leser lesen jede Seite unabhängig, ein Schiedsrichter entscheidet Abweichungen, und von Hand korrigierte Seiten
dienen als Maßstab dafür, wie nah die Modelle an der richtigen Lesung sind.

## Operating Context

Läuft als Container auf Unraid; die Docker-Fassung ist die Hauptfassung (das Windows-Programm bleibt, wie es ist).
Scans liegen in einer Freigabe, ein Unterordner je Buch. Bücher werden von Hand oder täglich nach Plan verarbeitet.
Modelle auf dem eigenen PC (LM Studio) können mitlesen. Ergebnisse gibt es als PDF, Text und Personenliste.

## Capabilities and Constraints

Vorhanden:
- Stapelverarbeitung mit Fortschritt, Anhalten, täglicher Lauf, Neuscan mit Vergleich alt/neu.
- Korrigieren einer Seite von Hand, Messung der Nähe zu den Korrekturen, Verbrauchsanzeige.
- KI-Zugang über OmniRoute, direkte API-Keys oder lokale Modelle (LM Studio, Ollama); Schalter „Nur kostenlose Modelle“.

Gewünscht, noch nicht vorhanden:
- Übersichtliche Einstellung, welche KI welche Aufgabe übernimmt (erster Leser, zweiter Leser, Schiedsrichter).
- Zugänge ohne OmniRoute: Google Gemini direkt, Anthropic, OpenAI, beliebiger OpenAI-kompatibler Server,
  oder nur lokale Modelle ohne Cloud.
- „Nur kostenlose Modelle“ als Einstellung.
- Im Editor markieren, was von Hand korrigiert wurde und von wem.
- Gelesenes verwalten und Notizen dazu erstellen.
- Später: direkte Übergabe an Gramps, mit Quellenangabe.
- Benutzerkonten statt des gemeinsamen Passworts: Der Admin vergibt sein Passwort beim ersten Anmelden und legt
  in einem Reiter der Einstellungen weitere Mitglieder an oder lädt sie per E-Mail ein. „Wer hat geändert“ ist
  das angemeldete Konto.

Offen:
- Was Mitglieder dürfen und was nur der Admin (KI-Zugänge, Schlüssel, Kosten, Läufe).
- Womit Einladungsmails verschickt werden (eigener SMTP-Zugang des Betreibers).
- Wie die erste Admin-Anmeldung geschützt wird, damit bei öffentlicher Erreichbarkeit kein Fremder schneller ist.
- Welche Aufgaben neben den drei Lesern noch wählbar sein sollen (etwa Personensuche).

## Brand Commitments

Name „Kurrentrixx“ (früher „Kurrentleser“). Logo: `app/logo.png`,
dunkelblaue Kachel, darauf cremefarben eine Kurrentzeile, die zu klaren Druckzeilen wird (#14245c, #f6efe0).
Vorlagen in `marke/`, fuer das Browser-Symbol die vereinfachte Fassung `app/favicon.png`. Oberfläche und Texte auf Deutsch.

## Evidence on Hand

Lauffähige Oberfläche in `app/gui.html` und `app/gui.py`, Ende-zu-Ende-Test in `test.py`. Die echten Scans und
Lesungen sind privat und gehören nicht ins Projekt; für Beispiele und Bildschirmfotos keine echten Personen verwenden.

## Product Principles

1. Das Original bleibt: Scans werden nie verändert, frühere Lesungen bleiben erhalten.
2. Nichts raten: unsichere Lesungen bleiben sichtbar markiert.
3. Die Handkorrektur gewinnt: keine KI überschreibt sie, und sie ist als solche erkennbar.
4. Der Nutzer bestimmt, welche Modelle lesen; auf Wunsch ausschließlich kostenlose.
5. Jede Angabe bleibt bis zu ihrer Seite im Buch zurückverfolgbar.

## Accessibility & Inclusion

Große, gut lesbare Schrift; Bedienung auf langes Lesen am PC-Bildschirm ausgelegt.
