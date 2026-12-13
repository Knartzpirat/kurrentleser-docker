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
Auf dem PC `pc-helfer\helfer.bat` starten (Python mit den Paketen aus `pc-helfer\requirements.txt`, NVIDIA-Karte).
In der Firewall nur private Netzwerke erlauben. Den Inhalt von `pc-helfer\token.txt` im Container als **PC-Helfer Token** eintragen,
dazu `http://PC-IP:8378`. Ist der PC aus, liest ein Cloud-Modell als Zweiter.

## Gut zu wissen
- Täglicher Lauf: Bücher ankreuzen, unter **Täglicher Lauf** speichern.
- Ergebnisse gibt es in der Freigabe und als Download beim Buch.
- Das Passwort steht im Unraid-Template im Klartext auf dem USB-Stick, wie bei anderen Containern auch.
- Test ohne Kosten: `python test.py`.
