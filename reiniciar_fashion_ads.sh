#!/usr/bin/env bash
# Reinicia o Vitrine Ads Manager: para os serviços, libera a porta e sobe tudo de novo.
#   ./reiniciar_fashion_ads.sh                 reinicia e abre o painel no navegador
#   ./reiniciar_fashion_ads.sh --sem-navegador reinicia sem abrir o navegador
#   ./reiniciar_fashion_ads.sh --all           reinicia também o WAHA (WhatsApp)
# Use depois de alterar código, trocar de provedor de IA ou quando o painel travar.
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PORT="${STREAMLIT_PORT:-8501}"
OPEN=1; ALL=""
for arg in "$@"; do
  case "$arg" in
    --sem-navegador) OPEN=0 ;;
    --all) ALL="--all" ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
  esac
done
notify() { command -v notify-send >/dev/null && notify-send -a "Vitrine Ads Manager" "$1" "${2:-}"; }

listening_pids() {  # PIDs que escutam na porta do painel
  if command -v lsof >/dev/null; then lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null
  elif command -v ss >/dev/null; then ss -ltnp "sport = :$PORT" 2>/dev/null | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u
  elif command -v fuser >/dev/null; then fuser -n tcp "$PORT" 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+$'
  else  # sem lsof/ss/fuser: procura em /proc quem escuta na porta
    "${PYTHON:-python3}" - "$PORT" <<'PY' 2>/dev/null
import os, sys
port = int(sys.argv[1]); inodes = set()
for f in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        for line in open(f).read().splitlines()[1:]:
            c = line.split()
            if c[3] == "0A" and int(c[1].split(":")[1], 16) == port:
                inodes.add(c[9])
    except OSError:
        pass
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            if os.readlink(f"/proc/{pid}/fd/{fd}").strip("socket:[]") in inodes:
                print(pid); break
    except OSError:
        pass
PY
  fi
}

echo "== Reiniciando Vitrine Ads Manager =="
notify "Reiniciando…" "Parando e iniciando os serviços."

echo "1) Parando serviços"
./parar_fashion_ads.sh $ALL

# Se o painel foi aberto fora dos scripts (sem arquivo .pid), a porta continua ocupada.
for _ in 1 2 3 4 5; do
  pids="$(listening_pids)"; [ -z "$pids" ] && break
  for pid in $pids; do
    if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q -E "streamlit|python"; then
      kill -TERM "$pid" 2>/dev/null && echo "  ✔ processo $pid liberou a porta $PORT"
    else
      echo "  ! a porta $PORT está em uso por outro programa (pid $pid); defina STREAMLIT_PORT"
      notify "Porta $PORT ocupada" "Outro programa usa a porta do painel."
      exit 1
    fi
  done
  sleep 1
done

echo "2) Iniciando serviços"
if [ "$OPEN" = "1" ]; then
  ./abrir_fashion_ads.sh   # inicia, espera o painel responder e abre o navegador
else
  ./iniciar_fashion_ads.sh
fi
code=$?
[ $code -eq 0 ] && notify "Reiniciado" "Vitrine Ads Manager em execução." || notify "Falha ao reiniciar" "Veja a pasta logs/."
exit $code
