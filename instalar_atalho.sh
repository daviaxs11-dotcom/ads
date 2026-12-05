#!/usr/bin/env bash
# Cria o atalho "Vitrine Ads Manager" no menu de aplicativos e na Área de Trabalho.
#   ./instalar_atalho.sh            instala
#   ./instalar_atalho.sh --remover  remove
set -eu
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
NAME="vitrine-ads-manager.desktop"
RESTART_NAME="vitrine-ads-reiniciar.desktop"

if [ "${1:-}" = "--remover" ]; then
  rm -f "$APPS/$NAME" "$DESK/$NAME" "$APPS/$RESTART_NAME" "$DESK/$RESTART_NAME"; echo "Atalhos removidos."; exit 0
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
Actions=Reiniciar;Parar;Status;

[Desktop Action Reiniciar]
Name=Reiniciar serviços
Exec=bash -c 'cd "$DIR" && ./reiniciar_fashion_ads.sh'

[Desktop Action Parar]
Name=Parar serviços
Exec=bash -c 'cd "$DIR" && ./parar_fashion_ads.sh'

[Desktop Action Status]
Name=Ver estado
Exec=bash -c 'cd "$DIR" && ./iniciar_fashion_ads.sh status; read -rp "Enter para fechar"'
Terminal=true
DESKTOP
chmod +x "$APPS/$NAME"

# Atalho próprio para reiniciar (aparece no menu e na Área de Trabalho)
cat > "$APPS/$RESTART_NAME" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=Reiniciar Vitrine Ads
Comment=Para e inicia novamente todos os serviços e abre o painel
Exec=bash -c 'cd "$DIR" && ./reiniciar_fashion_ads.sh'
Path=$DIR
Icon=view-refresh
Terminal=false
Categories=Office;Network;
DESKTOP
chmod +x "$APPS/$RESTART_NAME"

if [ -d "$DESK" ]; then
  for f in "$NAME" "$RESTART_NAME"; do
    cp "$APPS/$f" "$DESK/$f"; chmod +x "$DESK/$f"
    command -v gio >/dev/null && gio set "$DESK/$f" metadata::trusted true 2>/dev/null || true
  done
fi
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
echo "Atalhos instalados em: $APPS (Vitrine Ads Manager e Reiniciar Vitrine Ads)"; if [ -d "$DESK" ]; then echo "Cópias na Área de Trabalho: $DESK"; fi
