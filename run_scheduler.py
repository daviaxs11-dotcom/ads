"""Agendador independente do Streamlit (opcional, mais confiável para uso contínuo).

  python run_scheduler.py          # roda em loop, verificando a fila a cada 60 s
  python run_scheduler.py --once   # processa uma vez e sai (use no cron)
"""
import logging
import sys
import time

from modules.db import init_db
from modules.scheduler import process_due

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[logging.StreamHandler(sys.stdout)])
log = logging.getLogger("run_scheduler")

if __name__ == '__main__':
    init_db()
    if '--once' in sys.argv:
        print(process_due())
    else:
        while True:
            try:
                n = process_due()
                if n:
                    log.info("%s publicação(ões) processada(s)", n)
            except Exception:
                log.exception("Erro no ciclo do agendador")
            time.sleep(60)
