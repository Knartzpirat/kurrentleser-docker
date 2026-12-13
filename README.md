# Kurrentleser für Unraid

Liest alte Handschriften (Kirchenbücher und andere Dokumente) über OmniRoute, mit zwei Lesern und Schiedsrichter.
Unraid erledigt alles; ein PC mit NVIDIA-Karte kann optional als zweiter Leser mithelfen.

## Installieren
1. Auf GitHub einen Token erzeugen: **Settings → Developer settings → Fine-grained tokens → Generate new token**.
   Repository access: **Only select repositories → kurrentleser-docker**. Permissions: **Contents → Read-only**. Kurze Laufzeit wählen.
2. Im Unraid-Terminal diesen Befehl ausführen und den Token einfügen (er wird nicht angezeigt und nicht gespeichert):

```bash
read -rsp "GitHub-Token: " TOKEN; echo; export TOKEN; curl -fsSL -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github.raw" https://api.github.com/repos/Knartzpirat/kurrentleser-docker/contents/unraid/install.sh | bash; unset TOKEN
```

3. **Docker → Add Container → Template `kurrentleser`**, Passwort, OmniRoute-Adresse und API-Key eintragen, **Apply**.
4. Scans in die Freigabe `kurrentleser/scans` legen, je Buch ein Unterordner mit `.jpg`-Dateien.
   Schon vorhandene Ergebnisse (samt `register.json`) kommen nach `kurrentleser/ausgewertet`.
   Nie zwei Programme gleichzeitig auf denselben Daten arbeiten lassen.

**Aktualisieren:** denselben Befehl noch einmal, danach **Edit → Apply** beim Container.

## Cloudflare Tunnel
Beim Tunnel einen Public Hostname mit dem Dienst `http://IP-DES-UNRAID:8377` anlegen. Zusätzlich unter **Access → Applications**
dieselbe Adresse schützen, damit nicht allein das Passwort im Internet steht.

## PC-Helfer (optional)
Ein Windows-PC mit NVIDIA-Karte liest als zweiter Leser mit, solange er an ist. Sonst liest sofort ein Cloud-Modell.

1. Am PC die Oberfläche öffnen, unter **PC-Helfer** die Adresse prüfen (im Heimnetz `http://IP-DES-UNRAID:8377`)
   und **PC-Helfer herunterladen**.
2. ZIP entpacken, **installieren.bat** doppelklicken. Es richtet Python und die GPU-Pakete ein (einige GB),
   startet den Helfer und trägt ihn in den Autostart ein.
3. In der Oberfläche steht dann „Ein PC ist verbunden“.

Der PC fragt selbst beim Server nach Arbeit: keine IP-Adresse, kein offener Port am PC. Entfernen:
`%LOCALAPPDATA%\KurrentleserHelfer\deinstallieren.bat`. Hinter Cloudflare Access muss der PC die Heimnetz-Adresse benutzen.

## Gut zu wissen
- Täglicher Lauf: Bücher ankreuzen, unter **Täglicher Lauf** speichern.
- Ergebnisse gibt es in der Freigabe und als Download beim Buch.
- Das Passwort steht im Unraid-Template im Klartext auf dem USB-Stick, wie bei anderen Containern auch.
- Test ohne Kosten: `python test.py`.
