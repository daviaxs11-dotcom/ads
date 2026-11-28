#!/usr/bin/env bash
cd "$HOME/Área de trabalho/fashion_ads_manager"

echo "Encerrando Vitrine Ads Manager..."

for service in streamlit webhook images cloudflared; do
    file=".runtime/${service}.pid"
    if [ -f "$file" ]; then
        pid="$(cat "$file")"
        if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
        fi
        rm -f "$file"
    fi
done

docker compose -f docker-compose.waha.yml stop waha

echo "Serviços iniciados pelo atalho encerrados."
echo "Processos antigos que já estavam ativos podem continuar rodando."
