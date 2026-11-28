#!/usr/bin/env bash
# Usado pelo atalho: inicia os serviços, espera o painel responder e abre o navegador.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PORT="${STREAMLIT_PORT:-8501}"
URL="http://localhost:$PORT"
notify() { command -v notify-send >/dev/null && notify-send -a "Vitrine Ads Manager" "$1" "${2:-}"; }

notify "Iniciando…" "Subindo painel, agendador, vídeo e WhatsApp."
./iniciar_fashion_ads.sh >/dev/null 2>&1

for _ in $(seq 1 60); do   # até ~60 s
  if curl -fs -o /dev/null "$URL" 2>/dev/null || (exec 3<>/dev/tcp/127.0.0.1/"$PORT") 2>/dev/null; then
    notify "Pronto" "$URL"
    xdg-open "$URL" >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 1
done
notify "O painel não respondeu" "Veja logs/streamlit.log"
exit 1
