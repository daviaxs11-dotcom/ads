#!/usr/bin/env bash
# Para os serviços do Vitrine Ads Manager.
#   ./parar_fashion_ads.sh          para painel, webhook, agendador e worker (WAHA continua ligado)
#   ./parar_fashion_ads.sh --all    também para o WAHA (a sessão do WhatsApp é mantida no volume)
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
RUN="$PWD/.run"
for n in streamlit video_worker scheduler webhook public_images catalog_sync; do
  f="$RUN/$n.pid"; [ -f "$f" ] || { echo "  - $n: já parado"; continue; }
  pid=$(cat "$f"); 
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid" 2>/dev/null
    for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid" 2>/dev/null; echo "  ✔ $n encerrado à força"; else echo "  ✔ $n parado"; fi
  else echo "  - $n: já parado"; fi
  rm -f "$f"
done
if [ "${1:-}" = "--all" ] && command -v docker >/dev/null && [ -f docker-compose.waha.yml ]; then
  docker compose --env-file .env.waha -f docker-compose.waha.yml stop && echo "  ✔ WAHA parado"
fi
  