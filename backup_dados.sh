#!/usr/bin/env bash
# Backup privado do Vitrine Ads Manager, guardado FORA do repositório Git.
#   ./backup_dados.sh                    salva em ~/Backups/vitrine-ads
#   ./backup_dados.sh /caminho/destino   salva em outra pasta (pendrive, nuvem sincronizada...)
#   ./backup_dados.sh --com-videos       inclui também data/videos (pode ser grande)
# Guarda: banco de dados, fotos, chaves (.env.waha e .streamlit/secrets.toml) e, se pedido, vídeos.
# NÃO envie este arquivo ao GitHub: ele contém tokens e chaves.
set -eu
cd "$(dirname "$(readlink -f "$0")")"
DEST="$HOME/Backups/vitrine-ads"; VIDEOS=0
for arg in "$@"; do
  case "$arg" in
    --com-videos) VIDEOS=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) DEST="$arg" ;;
  esac
done
mkdir -p "$DEST"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/data"

if [ -s data/fashion_ads.db ]; then
  # cópia consistente mesmo com o painel aberto (o banco usa modo WAL)
  python3 - "$TMP/data/fashion_ads.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect("data/fashion_ads.db", timeout=30)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst); dst.close(); src.close()
PY
  echo "✔ banco de dados"
else
  echo "! AVISO: data/fashion_ads.db está vazio ou não existe — nada de banco a salvar."
fi
[ -d data/images ] && cp -r data/images "$TMP/data/" && echo "✔ fotos"
[ -d data/wan ] && cp -r data/wan "$TMP/data/" && echo "✔ workflow do Wan"
[ -d data/backups ] && cp -r data/backups "$TMP/data/" && echo "✔ backups automáticos do banco"
[ "$VIDEOS" = "1" ] && [ -d data/videos ] && cp -r data/videos "$TMP/data/" && echo "✔ vídeos"
[ -f .env.waha ] && cp .env.waha "$TMP/" && echo "✔ .env.waha"
if [ -f .streamlit/secrets.toml ]; then mkdir -p "$TMP/.streamlit"; cp .streamlit/secrets.toml "$TMP/.streamlit/"; echo "✔ secrets.toml"; fi

FILE="$DEST/vitrine-ads_$(date +%Y%m%d_%H%M%S).tar.gz"
tar -czf "$FILE" -C "$TMP" .
chmod 600 "$FILE"
# mantém só os 10 backups mais recentes
ls -1t "$DEST"/vitrine-ads_*.tar.gz 2>/dev/null | tail -n +11 | xargs -r rm -f
echo "Backup criado: $FILE ($(du -h "$FILE" | cut -f1))"
echo "Para restaurar: tar -xzf \"$FILE\" -C /pasta/do/projeto  (com o painel parado)"
