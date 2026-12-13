#!/bin/bash
# Richtet Ordner und Template auf Unraid ein. Das Image kommt fertig von GitHub, Updates danach ueber den Docker-Tab.
set -euo pipefail
ROH=https://raw.githubusercontent.com/Knartzpirat/kurrentleser-docker/main/unraid
IMAGE=ghcr.io/knartzpirat/kurrentleser-docker:latest

mkdir -p /mnt/user/appdata/kurrentleser /mnt/user/kurrentleser/scans /mnt/user/kurrentleser/ausgewertet
chown 99:100 /mnt/user/appdata/kurrentleser /mnt/user/kurrentleser /mnt/user/kurrentleser/scans /mnt/user/kurrentleser/ausgewertet

vorlagen=/boot/config/plugins/dockerMan/templates-user
vorlage=$vorlagen/my-kurrentleser.xml
mkdir -p "$vorlagen"
if [ -e "$vorlage" ]; then
  cp "$vorlage" "/mnt/user/appdata/kurrentleser/my-kurrentleser.xml.alt"
  # Nur diese drei Dinge aendern, deine Eingaben bleiben: Image von GitHub, Scans beschreibbar, altes Passwortfeld weg
  sed -i -e "s#<Repository>kurrentleser:lokal</Repository>#<Repository>$IMAGE</Repository>#" \
         -e '/Target="\/data\/scans"/ s/Mode="ro"/Mode="rw"/' \
         -e '/Target="KL_PASSWORT"/d' "$vorlage"
  echo "Template angepasst. Einmal noch: Docker-Tab -> kurrentleser -> Edit -> Apply."
else
  curl -fsSL "$ROH/kurrentleser.xml" -o "$vorlage"
  echo "Fertig. Jetzt: Docker-Tab -> Add Container -> Template 'kurrentleser' -> Felder ausfuellen -> Apply."
fi
echo "Kuenftige Updates: Docker-Tab -> Check for Updates -> apply update."
