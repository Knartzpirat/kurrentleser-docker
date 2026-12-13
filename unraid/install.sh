#!/bin/bash
# Richtet Ordner und Template auf Unraid ein. Das Image kommt fertig von GitHub, Updates danach ueber den Docker-Tab.
set -euo pipefail
ROH=https://raw.githubusercontent.com/Knartzpirat/kurrentrixx/main/unraid
IMAGE=ghcr.io/knartzpirat/kurrentrixx:latest

mkdir -p /mnt/user/appdata/kurrentrixx /mnt/user/kurrentrixx/scans /mnt/user/kurrentrixx/ausgewertet
chown 99:100 /mnt/user/appdata/kurrentrixx /mnt/user/kurrentrixx /mnt/user/kurrentrixx/scans /mnt/user/kurrentrixx/ausgewertet

vorlagen=/boot/config/plugins/dockerMan/templates-user
vorlage=$vorlagen/my-kurrentrixx.xml
mkdir -p "$vorlagen"
if [ -e "$vorlage" ]; then
  cp "$vorlage" "/mnt/user/appdata/kurrentrixx/my-kurrentrixx.xml.alt"
  # Nur diese drei Dinge aendern, deine Eingaben bleiben: Image von GitHub, Scans beschreibbar, altes Passwortfeld weg
  sed -i -e "s#<Repository>kurrentrixx:lokal</Repository>#<Repository>$IMAGE</Repository>#" \
         -e '/Target="\/data\/scans"/ s/Mode="ro"/Mode="rw"/' \
         -e '/Target="KL_PASSWORT"/d' "$vorlage"
  echo "Template angepasst. Einmal noch: Docker-Tab -> kurrentrixx -> Edit -> Apply."
else
  curl -fsSL "$ROH/kurrentrixx.xml" -o "$vorlage"
  echo "Fertig. Jetzt: Docker-Tab -> Add Container -> Template 'kurrentrixx' -> Felder ausfuellen -> Apply."
fi
echo "Kuenftige Updates: Docker-Tab -> Check for Updates -> apply update."
