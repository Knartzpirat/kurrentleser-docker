<div align="center">

<img src="app/logo.png" alt="Kurrentrixx-Logo" width="128">

# Kurrentrixx

**Alte Handschriften lesen, prüfen und durchsuchen.**
Kirchenbücher und andere Dokumente, als Container auf deinem Unraid.

[![Prüfung](https://github.com/Knartzpirat/kurrentrixx/actions/workflows/pruefen.yml/badge.svg)](https://github.com/Knartzpirat/kurrentrixx/actions/workflows/pruefen.yml)
[![Image](https://img.shields.io/badge/Image-ghcr.io-14245c)](https://github.com/Knartzpirat/kurrentrixx/pkgs/container/kurrentrixx)
![Plattform](https://img.shields.io/badge/Unraid-Docker-f15a2c)

[Installieren](#installieren) · [So wird gelesen](#so-wird-gelesen) · [Modelle](#modelle) · [Gemeinsam arbeiten](#gemeinsam-arbeiten) · [Betrieb](#betrieb)

</div>

---

## Was es kann

| | |
| --- | --- |
| **Zwei Leser, ein Schiedsrichter** | Jede Seite wird zweimal unabhängig gelesen. Weichen die Lesungen ab, entscheidet ein drittes Modell über die strittigen Stellen. |
| **Lokal oder Cloud** | Modelle auf deinem PC (LM Studio, Ollama), OmniRoute oder direkte API-Keys, je Aufgabe frei wählbar. |
| **Korrigieren neben dem Scan** | Von Hand geänderte Wörter sind unterstrichen, mit Name und Zeit. Frühere Fassungen bleiben erhalten. |
| **Finden** | Suche über alle Seiten, auch in anderer Schreibweise: Meyer findet Meier und Mayer. Dazu eigene Tags. |
| **Mitnehmen** | Je Buch als PDF, Text, JSON-Zeilen und Personenliste für Excel. |
| **Zu mehreren** | Konten mit Einladung, gleichzeitiges Korrigieren ohne gegenseitiges Überschreiben. |

## So wird gelesen

Buch für Buch, in Durchgängen. Fertige Seiten erscheinen erst im Abschluss.

```mermaid
flowchart LR
    S[Scans] --> V[Seiten vorbereiten]
    V --> L1[1. Leser]
    L1 --> L2[2. Leser]
    L2 --> Q{einig?}
    Q -- ja --> F[Abschluss: Text, PDF, Listen]
    Q -- nein --> R[Schiedsrichter]
    R --> F
    F --> K[Du prüfst und korrigierst]
```

## Installieren

**1.** Im Unraid-Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/Knartzpirat/kurrentrixx/main/unraid/install.sh | bash
```

**2.** **Docker → Add Container → Template `kurrentrixx`**, dann **Apply**.

**3.** Beim Container **Logs** öffnen, den **Einrichtungscode** ablesen und auf der Weboberfläche (Port `8377`) den Admin anlegen.

**4.** In den **Einstellungen** unter „Zugänge“ die Dienste eintragen und unter „Aufgaben“ wählen, welche KI was macht.

**5.** Scans in die Freigabe `kurrentrixx/scans` legen, je Buch ein Unterordner mit `.jpg`-Dateien, oder über die Oberfläche hochladen.
Schon vorhandene Ergebnisse (samt `register.json`) kommen nach `kurrentrixx/ausgewertet`.

> [!IMPORTANT]
> Nie zwei Programme gleichzeitig auf denselben Daten arbeiten lassen.

Meldet ein Dienst, dass sein Kontingent erreicht ist (429), und gibt es kein Ersatzmodell mehr, pausiert der Lauf bis zu
sechs Stunden und macht dann weiter. „Anhalten“ geht auch während der Pause. Bei „Nur kostenlos“ endet er wie bisher.

Unter **Verwalten** steht, wie der letzte Lauf endete und wie viele Seiten noch offen sind; **Weiterlesen** macht dort weiter.
Fertige Seiten und Lesungen bleiben bei Neustart, Anhalten und Limit erhalten. Mit „Nach Neustart oder Limit von selbst
weiterlesen“ geht ein unterbrochener Lauf nach dem Start sofort und nach einem Limit stündlich weiter; Angehaltenes nicht.

**Aktualisieren:** Docker-Tab → **Check for Updates** → beim Container **apply update**. Jeder Stand auf `main`, der die
Tests besteht, wird als Image veröffentlicht.

## Modelle

| Einstellungen | Wofür |
| --- | --- |
| **Aufgaben** | 1. Leser, 2. Leser, Schiedsrichter, Schlagwörter, je mit Ersatzmodell, wenn ein Kontingent leer ist |
| **Modelle** | Alles, was deine Dienste anbieten, mit Suche, „Testen“ und Favoriten |
| **Vergleiche** | Wer je Buch am besten las; mehrere Bücher auf einmal entscheiden |
| **Auswertung** | Genauigkeit gegen deine Korrekturen, Erfolg, Tempo und Fehler je Modell; unsichere Seiten zuerst |
| **Zugänge** | Adressen und API-Keys, auch die Anleitung für LM Studio |

- Der **Stern** neben einem Modell stellt es in jeder Auswahl nach oben.
- Große Dienste wie OmniRoute sind nach Anbieter gruppiert.
- Gibt es ein eingestelltes Modell nicht mehr oder ist sein Dienst nicht erreichbar, steht das direkt an der Aufgabe.

<details>
<summary><b>Wie der 2. Leser ausgewählt wird</b></summary>

Steht der 2. Leser auf „Automatisch“, prüft Kurrentrixx je Buch an bis zu drei Seiten, wer am besten liest: alle
Bildmodelle der eingerichteten lokalen Dienste und ein Cloud-Modell, oder die Modelle, die du selbst einträgst.
Ein kostenloser Leser gewinnt auch, wenn er höchstens 5 Punkte hinter dem besten liegt. Maßstab sind deine
Korrekturen; solange es keine gibt, die Übereinstimmung mit dem 1. Leser. Beim Einreihen wählst du die Testseiten
und ob du oder der Schiedsrichter entscheidet. Das Ergebnis gilt, bis sich die Auswahl ändert oder erstmals
Korrekturen da sind.

Liest du nur eine Seite neu und das Buch hat noch keinen 2. Leser, nimmt Kurrentrixx eines deiner Prüfmodelle
(lokale zuerst). Ohne eigene Liste nur ein lokales, sonst liest der 1. Leser allein. Die Cloud wird dabei nicht
ungefragt benutzt.

</details>

## Gemeinsam arbeiten

- Der **Admin** darf alles. **Mitglieder** lesen und korrigieren; Läufe, Ordner und Konten bleiben beim Admin. Ob ein
  Mitglied hochladen darf, stellt der Admin je Mitglied ein.
- Speichert jemand eine Seite, während du sie bearbeitest, wird nichts überschrieben: Du siehst die andere Fassung und
  entscheidest.
- Einladen unter **Einstellungen → Mitglieder**, per Mail (eigener SMTP-Zugang, mit Testmail) oder mit einem Link. Er
  gilt 7 Tage und nur einmal und zeigt auf die Adresse, unter der der Admin gerade arbeitet.

<details>
<summary><b>Passwort vergessen</b></summary>

- **Passwort vergessen** auf der Anmeldeseite schickt einen Link per Mail. Dafür braucht es den Postausgang und beim
  Konto eine Mailadresse.
- Unter **Mitglieder → Bearbeiten** erzeugt der Admin einen Link für ein neues Passwort.
- **Admin-Passwort vergessen, ohne Mail:** `konten.json` im appdata-Ordner löschen und den Container neu starten. Danach
  gibt es wieder einen Einrichtungscode; alle Konten müssen neu angelegt werden.

</details>

## Betrieb

<details>
<summary><b>Lesen planen und Dateien hochladen</b></summary>

- Unter **Verwalten** Bücher in **Als Nächstes** stellen und sortieren, auch während gelesen wird. Der tägliche Lauf
  liest dieselbe Warteschlange.
- Hochladen: Bilder, ganze Ordner oder Archive (**ZIP, RAR, 7z**). Vorhandene Dateien werden nie überschrieben oder
  gelöscht. PNG, TIFF, BMP und WebP bekommen eine JPG-Fassung zum Lesen. PDF und Archive mit Passwort gehen noch nicht.

</details>

<details>
<summary><b>Von außen erreichen (Cloudflare Tunnel)</b></summary>

Beim Tunnel einen Public Hostname mit dem Dienst `http://IP-DES-UNRAID:8377` anlegen. Zusätzlich unter
**Access → Applications** dieselbe Adresse schützen, damit nicht allein die Anmeldung im Internet steht (Mitglieder dort
ebenfalls zulassen).

</details>

<details>
<summary><b>Zugang für KI-Assistenten (MCP)</b></summary>

Claude und andere Programme mit MCP können die Seiten durchsuchen, lesen und die Scans ansehen, aber nichts ändern.
Über `statistik` und `fehler` sehen sie auch die Auswertung und können empfehlen, welches Modell welches Buch lesen soll.

1. Als Admin unter **Einstellungen → Zugang für KI-Assistenten** einen Schlüssel erzeugen.
2. Den angezeigten Befehl (`claude mcp add …`) einmal am PC ausführen. Der Schlüssel wird nur dabei angezeigt.

Die Adresse ist `/mcp`. Steht vor der Domain Cloudflare Access, muss `/mcp` davon ausgenommen sein oder die Verbindung
im Heimnetz laufen. **Zugang abschalten** macht den Schlüssel sofort ungültig.

</details>

<details>
<summary><b>Wo Geheimnisse liegen</b></summary>

In der Oberfläche eingetragene API-Keys stehen im Klartext in `einstellungen.json` im appdata-Ordner. Passwörter werden
nur gehasht gespeichert; das Passwort des Mail-Postausgangs muss in `konten.json` lesbar bleiben.

</details>

## Entwickeln

```bash
pip install -r requirements.txt
python app/kb.py selbsttest
python app/messen.py selbsttest
python test.py
```

Die Tests laufen mit Attrappen und kosten nichts. Ablauf, Schalter und Messen: [docs/ARCHITEKTUR.md](docs/ARCHITEKTUR.md). Python-Standardserver in `app/gui.py`, Oberfläche in `app/gui.html`,
Leselauf in `app/kb.py`.
