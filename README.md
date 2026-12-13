# Kurrentrixx

<img src="app/logo.png" alt="Kurrentrixx-Logo" width="160">

Für Unraid. Projekt, Image und Container tragen technisch noch den alten Namen `kurrentleser`.

Liest alte Handschriften (Kirchenbücher und andere Dokumente) über OmniRoute, mit zwei Lesern und Schiedsrichter.
Unraid erledigt alles; ein PC mit NVIDIA-Karte kann optional als zweiter Leser mithelfen.

## Installieren
1. Im Unraid-Terminal ausführen:

```bash
curl -fsSL https://raw.githubusercontent.com/Knartzpirat/kurrentleser-docker/main/unraid/install.sh | bash
```

2. **Docker → Add Container → Template `kurrentleser`**, OmniRoute-Adresse und API-Key eintragen, **Apply**.
3. Beim Container **Logs** öffnen, den **Einrichtungscode** ablesen und auf der Weboberfläche den Admin anlegen.
4. Scans in die Freigabe `kurrentleser/scans` legen, je Buch ein Unterordner mit `.jpg`-Dateien.
   Schon vorhandene Ergebnisse (samt `register.json`) kommen nach `kurrentleser/ausgewertet`.
   Nie zwei Programme gleichzeitig auf denselben Daten arbeiten lassen.

**Aktualisieren:** Docker-Tab → **Check for Updates** → beim Container **apply update**. Jeder Stand, der die Tests
auf GitHub besteht, wird als Image veröffentlicht. Den Befehl aus Schritt 1 braucht es dafür nicht mehr.

## Konten
- Der **Admin** darf alles. **Mitglieder** lesen und korrigieren; Läufe, Ordner, PC-Helfer und Konten bleiben beim Admin.
  Ob ein Mitglied hochladen darf, stellt der Admin je Mitglied ein.
- Mitglieder lädt der Admin unter **Einstellungen → Mitglieder** ein: per Mail (mit eigenem SMTP-Zugang) oder mit
  einem Link zum Weitergeben. Der Link gilt 7 Tage und nur einmal. Die Adresse im Link ist die, unter der der Admin
  gerade selbst arbeitet.
- Beim Korrigieren wird gespeichert, wer was geändert hat; von Hand geänderte Wörter sind unterstrichen.
- **Admin-Passwort vergessen:** `konten.json` im appdata-Ordner löschen und den Container neu starten. Danach gibt es
  wieder einen Einrichtungscode; alle Konten müssen neu angelegt werden.
- Das frühere gemeinsame Passwort (`KL_PASSWORT`) wird nicht mehr gebraucht und kann aus dem Container entfernt werden.

## Dokumente hochladen
Admins und Mitglieder mit dem Recht **Hochladen** laden Bilder, ganze Ordner oder Archive (**ZIP, RAR, 7z**) über die
Oberfläche hoch. Die Freigabe `scans` braucht dafür Schreibrecht; das Template richtet es so ein.

- Vorhandene Dateien werden nie überschrieben oder gelöscht.
- PNG, TIFF, BMP und WebP bekommen eine JPG-Fassung zum Lesen, das Original bleibt daneben.
- PDF und Archive mit Passwort gehen noch nicht.

## Cloudflare Tunnel
Beim Tunnel einen Public Hostname mit dem Dienst `http://IP-DES-UNRAID:8377` anlegen. Zusätzlich unter **Access → Applications**
dieselbe Adresse schützen, damit nicht allein die Anmeldung im Internet steht (Mitglieder dort ebenfalls zulassen).

## PC-Helfer (optional)
Ein Windows-PC mit NVIDIA-Karte liest als zweiter Leser mit, solange er an ist. Sonst liest sofort ein Cloud-Modell.

1. Am PC die Oberfläche öffnen, unter **PC-Helfer** die Adresse prüfen (im Heimnetz `http://IP-DES-UNRAID:8377`)
   und **PC-Helfer herunterladen**.
2. ZIP entpacken, **installieren.bat** doppelklicken. Es richtet Python und die GPU-Pakete ein (einige GB),
   startet den Helfer und trägt ihn in den Autostart ein.
3. In der Oberfläche steht dann „Ein PC ist verbunden“.

Der PC fragt selbst beim Server nach Arbeit: keine IP-Adresse, kein offener Port am PC. Entfernen:
`%LOCALAPPDATA%\KurrentleserHelfer\deinstallieren.bat`. Hinter Cloudflare Access muss der PC die Heimnetz-Adresse benutzen.

## Zugang für KI-Assistenten (optional)

Claude und andere Programme mit MCP können die Seiten durchsuchen, lesen und die Scans ansehen, aber nichts ändern.

1. Als Admin unter **Einstellungen → Zugang für KI-Assistenten** einen Schlüssel erzeugen.
2. Den angezeigten Befehl (`claude mcp add …`) einmal am PC ausführen. Der Schlüssel wird nur dabei angezeigt.

Die Adresse ist `/mcp`. Steht vor der Domain zusätzlich Cloudflare Access, muss `/mcp` davon ausgenommen sein
oder die Verbindung im Heimnetz laufen. **Zugang abschalten** macht den Schlüssel sofort ungültig.

## Gut zu wissen
- Reihenfolge: unter **Verwalten** Bücher in **Als Nächstes** stellen und sortieren, auch während gelesen wird.
- Täglicher Lauf: unter **Verwalten** einschalten, er liest dieselbe Warteschlange.
- Ergebnisse gibt es in der Freigabe und als Download beim Buch.
- Der OmniRoute-Schlüssel steht im Unraid-Template im Klartext auf dem USB-Stick, wie bei anderen Containern auch.
  Passwörter werden nur gehasht gespeichert; das Passwort des Mail-Postausgangs muss in `konten.json` lesbar bleiben.
- Test ohne Kosten: `python test.py`.
- Die Suche findet Namen auch in anderer Schreibweise: Meyer, Meier und Mayer, Schmidt und Schmid.
