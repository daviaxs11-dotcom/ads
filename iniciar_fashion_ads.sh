#!/usr/bin/env bash
set -u

cd "$HOME/Área de trabalho/fashion_ads_manager"
mkdir -p .runtime logs

port_up() {
    ss -ltnH "sport = :$1" 2>/dev/null | grep -q .
}

echo "Iniciando Vitrine Ads Manager..."

echo "WAHA e webhook do WhatsApp não serão iniciados pelo projeto."

if ! port_up 8765; then
    nohup .venv/bin/python scripts/public_images.py \
        >> logs/images.log 2>&1 </dev/null &
    echo $! > .runtime/images.pid
fi

if ! pgrep -f '[c]loudflared tunnel --url http://127.0.0.1:8765' >/dev/null; then
    nohup cloudflared tunnel --url http://127.0.0.1:8765 \
        > logs/cloudflared.log 2>&1 </dev/null &
    echo $! > .runtime/cloudflared.pid

    for i in $(seq 1 20); do
        sleep 1
        PUBLIC_URL="$(grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' logs/cloudflared.log | tail -1 || true)"
        if [ -n "$PUBLIC_URL" ]; then
            .venv/bin/python -c \
                "from modules.db import set_setting; set_setting('meta_public_base_url', '$PUBLIC_URL')"
            echo "URL pública das imagens atualizada."
            break
        fi
    done
fi

if ! pgrep -f '[r]un_video_worker.py' >/dev/null; then
    nohup .venv/bin/python -u run_video_worker.py \
        >> logs/video_worker.log 2>&1 </dev/null &
    echo $! > .runtime/video_worker.pid
    echo "Worker de vídeos iniciado."
else
    echo "Worker de vídeos já está ativo."
fi

if ! port_up 8501; then
    nohup .venv/bin/streamlit run app.py \
        --server.port 8501 \
        >> logs/streamlit.log 2>&1 </dev/null &
    echo $! > .runtime/streamlit.pid
fi

for i in $(seq 1 20); do
    if port_up 8501; then
        break
    fi
    sleep 1
done

if port_up 8501; then
    echo "Vitrine Ads Manager iniciado."
    xdg-open http://127.0.0.1:8501 >/dev/null 2>&1 &
else
    echo "O painel não iniciou. Consulte logs/streamlit.log."
fi