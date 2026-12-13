#!/bin/bash
# Kurrentleser auf Unraid installieren oder aktualisieren. TOKEN = GitHub-Token mit Lesezugriff auf dieses Projekt.
set -euo pipefail
REPO=Knartzpirat/kurrentleser-docker
: "${TOKEN:?TOKEN fehlt}"
command -v docker >/dev/null || { echo "Docker ist auf diesem Server nicht aktiv"; exit 1; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
echo "Lade das Projekt ..."
curl -fsSL -H "Authorization: Bearer $TOKEN" "https://api.github.com/repos/$REPO/tarball/main" | tar -xz -C "$tmp" --strip-components=1
echo "Baue das Image ..."
docker build -t kurrentleser:lokal "$tmp"

mkdir -p /mnt/user/appdata/kurrentleser /mnt/user/kurrentleser/scans /mnt/user/kurrentleser/ausgewertet
chown 99:100 /mnt/user/appdata/kurrentleser /mnt/user/kurrentleser /mnt/user/kurrentleser/scans /mnt/user/kurrentleser/ausgewertet

vorlagen=/boot/config/plugins/dockerMan/templates-user
mkdir -p "$vorlagen"
if [ -e "$vorlagen/my-kurrentleser.xml" ]; then
  echo "Template ist schon da, deine Eingaben bleiben."
  echo "Fertig. Neues Image uebernehmen: Docker-Tab -> kurrentleser -> Edit -> Apply."
else
  cp "$tmp/unraid/kurrentleser.xml" "$vorlagen/my-kurrentleser.xml"
  echo "Fertig. Jetzt: Docker-Tab -> Add Container -> Template 'kurrentleser' -> Felder ausfuellen -> Apply."
fi
