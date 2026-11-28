"""Executa o agendador como processo independente do Streamlit."""
import logging
import time
from modules.db import init_db
from modules.scheduler import start_background

if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    init_db()
    start_background()
    logging.info('Agendador Vitrine Ads ativo. Ctrl+C para encerrar.')
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        logging.info('Agendador encerrado.')
