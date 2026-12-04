#!/usr/bin/env bash

set -u

BASE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$BASE" || exit 1

PY="$BASE/.venv/bin/python"
RUN="$BASE/.run"
LOGS="$BASE/logs"

mkdir -p "$RUN" "$LOGS"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

ok()   { echo -e "${GREEN}✔ $*${NC}"; }
warn() { echo -e "${YELLOW}! $*${NC}"; }
fail() { echo -e "${RED}✘ $*${NC}"; }

listener_pid() {
    ss -ltnp "sport = :$1" 2>/dev/null |
        sed -n 's/.*pid=\([0-9]\+\).*/\1/p' |
        head -n 1
}

cmdline() {
    tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null
}

check_owner() {
    local port="$1"
    local expected="$2"
    local pid

    pid="$(listener_pid "$port")"

    [ -z "$pid" ] && return 0

    if cmdline "$pid" | grep -qE "$expected"; then
        return 0
    fi

    fail "Porta $port ocupada por processo não reconhecido."
    echo "PID: $pid"
    echo "Comando: $(cmdline "$pid")"
    return 1
}

status() {
    echo
    echo "========== CONTROLE DE PORTAS =========="

    for port in 3000 8501 8765 8766 20241; do
        pid="$(listener_pid "$port")"

        if [ -n "$pid" ]; then
            echo -e "${GREEN}PORTA $port: OCUPADA${NC}"
            echo "PID: $pid"
            echo "Processo: $(cmdline "$pid")"
        else
            echo -e "${YELLOW}PORTA $port: LIVRE${NC}"
        fi
        echo
    done

    echo "========== SERVIÇOS =========="

    curl -fsS --max-time 3 \
        http://127.0.0.1:8501/_stcore/health >/dev/null 2>&1 \
        && ok "Streamlit funcionando" \
        || warn "Streamlit indisponível"

    curl -fsS --max-time 3 \
        http://127.0.0.1:8766/ >/dev/null 2>&1 \
        && ok "Servidor de imagens respondendo" \
        || warn "Servidor de imagens indisponível"

    pgrep -af 'cloudflared tunnel --url' \
        || warn "Cloudflare Tunnel não encontrado"

    echo
    "$BASE/iniciar_fashion_ads.sh" status 2>/dev/null || true
}

start_images() {
    local pid

    pid="$(listener_pid 8766)"

    if [ -n "$pid" ]; then
        if cmdline "$pid" | grep -q 'scripts/public_images.py'; then
            echo "$pid" > "$RUN/public_images.pid"
            ok "Servidor de imagens já está funcionando (PID $pid)"
            return 0
        fi

        fail "Porta 8766 ocupada por processo desconhecido."
        echo "$(cmdline "$pid")"
        return 1
    fi

    echo "Iniciando servidor público de imagens..."

    setsid nohup "$PY" -u scripts/public_images.py \
        >> "$LOGS/public_images.log" 2>&1 < /dev/null &

    pid=$!
    echo "$pid" > "$RUN/public_images.pid"

    for _ in $(seq 1 15); do
        sleep 1
        local_listener="$(listener_pid 8766)"

        if [ -n "$local_listener" ] &&
           cmdline "$local_listener" | grep -q 'scripts/public_images.py'; then
            echo "$local_listener" > "$RUN/public_images.pid"
            ok "Servidor de imagens iniciado (PID $local_listener)"
            return 0
        fi

        if ! kill -0 "$pid" 2>/dev/null; then
            break
        fi
    done

    fail "Servidor de imagens não iniciou. Consulte logs/public_images.log."
    return 1
}

stop_old_tunnel() {
    local pid target

    # Migra somente o túnel antigo deste projeto (8765).
    while read -r pid target; do
        [ -n "${pid:-}" ] || continue

        if [ "$target" = "http://127.0.0.1:8765" ]; then
            if cmdline "$pid" | grep -q 'cloudflared tunnel'; then
                warn "Removendo encaminhamento antigo do túnel (8765)."
                kill -TERM "$pid" 2>/dev/null || true
                sleep 2
            fi
        fi
    done < <(
        ps -eo pid=,args= |
        awk '$2=="cloudflared" && $3=="tunnel" && $4=="--url" {
            print $1, $5
        }'
    )
}

start_tunnel() {
    local pid url

    if ! command -v cloudflared >/dev/null 2>&1; then
        fail "cloudflared não está instalado."
        return 1
    fi

    stop_old_tunnel

    pid="$(listener_pid 8766)"
    if [ -z "$pid" ]; then
        fail "Servidor de imagens não está escutando na porta 8766."
        return 1
    fi

    # Reaproveita o túnel correto se já estiver funcionando.
    while read -r pid target; do
        [ -n "${pid:-}" ] || continue

        if [ "$target" = "http://127.0.0.1:8766" ]; then
            echo "$pid" > "$RUN/cloudflared.pid"
            ok "Cloudflare já encaminha para 8766 (PID $pid)"
            update_public_url
            return $?
        fi
    done < <(
        ps -eo pid=,args= |
        awk '$2=="cloudflared" && $3=="tunnel" && $4=="--url" {
            print $1, $5
        }'
    )

    echo "Iniciando Cloudflare Tunnel para a porta 8766..."

    # Evita capturar uma URL de uma execução anterior.
    : > "$LOGS/cloudflared.log"

    setsid nohup cloudflared tunnel \
        --url http://127.0.0.1:8766 \
        >> "$LOGS/cloudflared.log" 2>&1 < /dev/null &

    pid=$!
    echo "$pid" > "$RUN/cloudflared.pid"

    for _ in $(seq 1 40); do
        sleep 1

        url="$(
            grep -Eo 'https://[a-zA-Z0-9.-]+\.trycloudflare\.com' \
                "$LOGS/cloudflared.log" | tail -1
        )"

        if [ -n "$url" ]; then
            ok "Cloudflare Tunnel iniciado: $url"
            update_public_url
            return $?
        fi

        if ! kill -0 "$pid" 2>/dev/null; then
            fail "Cloudflare encerrou inesperadamente."
            tail -n 20 "$LOGS/cloudflared.log"
            return 1
        fi
    done

    fail "Não foi possível obter a URL pública do Cloudflare."
    tail -n 20 "$LOGS/cloudflared.log"
    return 1
}

update_public_url() {
    local url

    url="$(
        grep -Eo 'https://[a-zA-Z0-9.-]+\.trycloudflare\.com' \
            "$LOGS/cloudflared.log" | tail -1
    )"

    if [ -z "$url" ]; then
        fail "URL pública não encontrada."
        return 1
    fi

    PUBLIC_URL="$url" "$PY" - <<'PY'
import os
from modules.db import set_setting

url = os.environ["PUBLIC_URL"]
set_setting("meta_public_base_url", url)
print("URL pública salva nas configurações:", url)
PY

    test_public_image
}

test_public_image() {
    local url image relative code content_type

    url="$(
        "$PY" - <<'PY'
from modules.db import setting
print((setting("meta_public_base_url") or "").strip().rstrip("/"))
PY
    )"

    image="$(find static/fashion_ads -maxdepth 1 -type f \
        \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' \) \
        -print -quit)"

    if [ -z "$image" ]; then
        warn "Nenhuma imagem disponível para teste."
        return 0
    fi

    relative="${image#static/}"

    echo "Testando imagem pública: $relative"

    code="$(
        curl -sS -L --max-time 30 \
            -o /tmp/fashion_public_image_test \
            -w '%{http_code}' \
            "$url/$relative"
    )" || code="000"

    content_type="$(
        curl -sSI -L --max-time 15 "$url/$relative" 2>/dev/null |
        grep -i '^content-type:' | tail -1 | tr -d '\r'
    )"

    echo "HTTP: $code"
    echo "Content-Type: ${content_type:-não identificado}"

    if [ "$code" = "200" ] && file /tmp/fashion_public_image_test |
        grep -qiE 'JPEG|PNG|Web/P'; then
        ok "Imagem acessível publicamente."
    else
        fail "Imagem pública ainda não está funcionando."
        return 1
    fi
}

start_all() {
    echo "========== INICIANDO SERVIÇOS =========="

    [ -x "$PY" ] || {
        fail "Ambiente virtual não encontrado."
        return 1
    }

    # Não interfere no WAHA já existente.
    check_owner 8501 'streamlit run app.py' || return 1
    check_owner 8765 'run_whatsapp_webhook.py|whatsapp_intake' || return 1
    check_owner 8766 'scripts/public_images.py' || return 1

    # O script original inicia os serviços centrais.
    # PUBLIC_IMAGES=0 evita iniciar duas cópias do servidor de imagens.
    PUBLIC_IMAGES=0 "$BASE/iniciar_fashion_ads.sh" || return 1

    start_images || return 1
    start_tunnel || return 1

    echo
    status
}

stop_tunnel() {
    local pid target

    while read -r pid target; do
        [ -n "${pid:-}" ] || continue

        if [[ "$target" = "http://127.0.0.1:8765" ||
              "$target" = "http://127.0.0.1:8766" ]]; then
            if cmdline "$pid" | grep -q 'cloudflared tunnel'; then
                kill -TERM "$pid" 2>/dev/null || true
                ok "Cloudflare Tunnel encerrado (PID $pid)"
            fi
        fi
    done < <(
        ps -eo pid=,args= |
        awk '$2=="cloudflared" && $3=="tunnel" && $4=="--url" {
            print $1, $5
        }'
    )

    rm -f "$RUN/cloudflared.pid"
}

stop_all() {
    echo "========== PARANDO SERVIÇOS =========="

    stop_tunnel

    # O script original preserva o WAHA e sua sessão.
    "$BASE/parar_fashion_ads.sh"

    echo
    status
}

case "${1:-status}" in
    status)
        status
        ;;
    iniciar|start)
        start_all
        ;;
    parar|stop)
        stop_all
        ;;
    reiniciar|restart)
        stop_all && start_all
        ;;
    iniciar-tunel)
        start_images && start_tunnel
        ;;
    testar|test)
        test_public_image
        ;;
    *)
        echo "Uso: $0 {status|iniciar|parar|reiniciar|testar}"
        exit 1
        ;;
esac
