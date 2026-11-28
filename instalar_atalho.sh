#!/usr/bin/env bash
# Cria o atalho "Vitrine Ads Manager" no menu de aplicativos e na Área de Trabalho.
#   ./instalar_atalho.sh            instala
#   ./instalar_atalho.sh --remover  remove
set -eu
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
NAME="vitrine-ads-manager.desktop"

if [ "${1:-}" = "--remover" ]; then
  rm -f "$APPS/$NAME" "$DESK/$NAME"; echo "Atalho removido."; exit 0
fi
chmod +x "$DIR"/*.sh
mkdir -p "$APPS"
cat > "$APPS/$NAME" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=Vitrine Ads Manager
Comment=Inicia o painel de anúncios e abre no navegador
Exec=bash -c 'cd "$DIR" && ./abrir_fashion_ads.sh'
Path=$DIR
Icon=applications-internet
Terminal=false
Categories=Office;Network;
Actions=Parar;Status;

[Desktop Action Parar]
Name=Parar serviços
Exec=bash -c 'cd "$DIR" && ./parar_fashion_ads.sh'

[Desktop Action Status]
Name=Ver estado
Exec=bash -c 'cd "$DIR" && ./iniciar_fashion_ads.sh status; read -rp "Enter para fechar"'
Terminal=true
DESKTOP
chmod +x "$APPS/$NAME"
if [ -d "$DESK" ]; then
  cp "$APPS/$NAME" "$DESK/$NAME"; chmod +x "$DESK/$NAME"
  command -v gio >/dev/null && gio set "$DESK/$NAME" metadata::trusted true 2>/dev/null || true
fi
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
echo "Atalho instalado em: $APPS/$NAME"; [ -d "$DESK" ] && echo "Cópia na Área de Trabalho: $DESK/$NAME"
