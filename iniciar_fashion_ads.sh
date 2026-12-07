#!/usr/bin/env bash
# Inicia todos os serviços do Vitrine Ads Manager.
#   ./iniciar_fashion_ads.sh            sobe tudo (o que já estiver rodando é mantido)
#   ./iniciar_fashion_ads.sh status     mostra o estado de cada serviço
# Variáveis opcionais:
#   STREAMLIT_PORT=8501   PUBLIC_IMAGES=1 (sobe scripts/public_images.py na porta 8766)
#   SKIP_WAHA=1           não mexe no Docker/WAHA
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
ROOT="$PWD"
RUN="$ROOT/.run"; LOGS="$ROOT/logs"
mkdir -p "$RUN" "$LOGS" data
PY="$ROOT/.venv/bin/python"
PORT="${STREAMLIT_PORT:-8501}"

ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✘\033[0m %s\n' "$*"; }

alive() {  # alive <nome>: o pid do arquivo existe e ainda é um processo Python (evita pid reaproveitado)
  local f="$RUN/$1.pid" pid
  [ -f "$f" ] || return 1
  pid=$(cat "$f" 2>/dev/null)
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q -E "python|streamlit"
}

start() {  # start <nome> <comando...>
  local name="$1"; shift
  if alive "$name"; then ok "$name já está rodando (pid $(cat "$RUN/$name.pid"))"; return 0; fi
  rm -f "$RUN/$name.pid"
  setsid nohup "$@" >>"$LOGS/$name.log" 2>&1 < /dev/null &
  echo $! > "$RUN/$name.pid"
  sleep 1.5
  if alive "$name"; then ok "$name iniciado (pid $(cat "$RUN/$name.pid")) — log: logs/$name.log"
  else fail "$name caiu ao iniciar. Últimas linhas do log:"; tail -n 8 "$LOGS/$name.log" | sed 's/^/      /'; return 1; fi
}

if [ "${1:-}" = "status" ]; then
  for n in streamlit webhook scheduler video_worker public_images catalog_sync; do
    if alive "$n"; then ok "$n rodando (pid $(cat "$RUN/$n.pid"))"; else warn "$n parado"; fi
  done
  command -v docker >/dev/null && docker ps --format '{{.Names}} {{.Status}}' 2>/dev/null | grep -i waha | sed 's/^/  WAHA: /'
  exit 0
fi

echo "== Vitrine Ads Manager =="
[ -x "$PY" ] || { fail "Ambiente virtual não encontrado em .venv. Crie com: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }
"$PY" -c "import streamlit" 2>/dev/null || { fail "Streamlit não instalado no .venv. Rode: .venv/bin/pip install -r requirements.txt"; exit 1; }
"$PY" -c "import numpy" 2>/dev/null || { fail "Dependência numpy ausente. Rode: .venv/bin/pip install -r requirements.txt"; exit 1; }
"$PY" -c "from modules.db import init_db; init_db()" || { fail "Falha ao preparar o banco de dados."; exit 1; }
ok "banco de dados pronto"

# 1) WAHA (WhatsApp)
if [ "${SKIP_WAHA:-0}" = "1" ]; then warn "WAHA ignorado (SKIP_WAHA=1)"
elif ! command -v docker >/dev/null; then warn "Docker não encontrado: WhatsApp/aprovações não funcionarão"
elif [ ! -f .env.waha ]; then warn ".env.waha ausente (copie de .env.waha.example): WAHA não iniciado"
elif [ ! -f docker-compose.waha.yml ]; then warn "docker-compose.waha.yml ausente: WAHA não iniciado"
else
  if docker compose --env-file .env.waha -f docker-compose.waha.yml up -d >>"$LOGS/waha.log" 2>&1; then
    ok "WAHA ativo (porta do compose: $(grep -oE '127.0.0.1:[0-9]+' docker-compose.waha.yml | head -1)) — confira a mesma URL em Configurações > WhatsApp"
  else fail "WAHA não subiu (veja logs/waha.log)"; fi
fi

# 2) processos Python (cada um independente: se um cair, os outros seguem)
start catalog_sync "$PY" -u run_catalog_sync.py
start webhook      "$PY" -u run_whatsapp_webhook.py
start video_worker nice -n 5 "$PY" -u run_video_worker.py
start scheduler    "$PY" -u run_scheduler.py
[ "${PUBLIC_IMAGES:-0}" = "1" ] && start public_images "$PY" -u scripts/public_images.py

# 3) painel (por último). enableStaticServing é necessário para o Instagram buscar fotos em /app/static
start streamlit "$PY" -m streamlit run app.py --server.port "$PORT" --server.headless true \
  --server.enableStaticServing true --browser.gatherUsageStats false

# 4) servidor de imagens + Cloudflare Tunnel
# PUBLIC_IMAGES=0 é usado pelo controlador para evitar chamadas duplicadas.
if [ "${PUBLIC_IMAGES:-1}" = "1" ]; then
  echo
  echo "== Imagens públicas / Cloudflare Tunnel =="
  if ! "$ROOT/controle_portas.sh" iniciar-tunel; then
    echo "AVISO: Cloudflare Tunnel ou imagem pública indisponível no momento."
    echo "O painel e os demais serviços continuarão funcionando."
    echo "Verifique logs/cloudflared.log e tente iniciar o túnel novamente."
  fi
fi


echo
echo "Painel: http://localhost:$PORT   |   Estado: ./iniciar_fashion_ads.sh status   |   Parar: ./parar_fashion_ads.sh   |   Reiniciar: ./reiniciar_fashion_ads.sh"
