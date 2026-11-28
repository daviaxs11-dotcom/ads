"""Worker contínuo de vídeos. Gera MP4 e solicita aprovação; nunca publica."""
from __future__ import annotations

import logging
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from modules.db import BASE, conn, execute, init_db, product, query
from modules.images import split_images
from modules.video_generator import generate_product_video

logger = logging.getLogger("fashion_ads_video_worker")
VIDEO_DIR = (BASE / "data" / "videos").resolve()
ELIGIBLE = ("Rascunho", "Agendado", "Aguardando aprovação", "Aprovado", "Falha")
VIDEO_CHANNELS = ("Facebook", "Instagram", "YouTube")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _valid_video(value):
    if not value:
        return False
    try:
        path = Path(value).expanduser().resolve()
        return VIDEO_DIR in path.parents and path.is_file() and path.suffix.lower() == ".mp4" and path.stat().st_size > 0
    except OSError:
        return False


def enqueue_missing_video_jobs():
    rows = query(
        "SELECT DISTINCT p.id FROM products p "
        "JOIN publications x ON x.product_id=p.id "
        "WHERE p.status='Ativo' AND x.media_type='video' "
        "AND x.channel IN ('Facebook','Instagram','YouTube') "
        "AND x.status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY p.id"
    )
    queued = 0

    for row in rows:
        pid = row["id"]
        pubs = query(
            "SELECT status,media_path,approval_sent_at FROM publications "
            "WHERE product_id=? AND media_type='video' "
            "AND channel IN ('Facebook','Instagram','YouTube') "
            "AND status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha')",
            (pid,),
        )

        needs = any(
            (not _valid_video(r.get("media_path")))
            or (r["status"] == "Aguardando aprovação" and not r.get("approval_sent_at"))
            or r["status"] in ("Rascunho", "Agendado", "Falha")
            for r in pubs
        )
        if not needs:
            continue

        existing = query("SELECT * FROM video_jobs WHERE product_id=?", (pid,))
        if not existing:
            execute(
                "INSERT OR IGNORE INTO video_jobs(product_id,status,created_at,updated_at) "
                "VALUES(?,'Pendente',?,?)",
                (pid, _now(), _now()),
            )
            queued += 1
        elif existing[0]["status"] == "Concluído":
            execute(
                "UPDATE video_jobs SET status='Pendente',next_attempt_at=NULL,"
                "last_error=NULL,updated_at=? WHERE product_id=? AND status='Concluído'",
                (_now(), pid),
            )
            queued += 1

    return queued



def _claim_job():
    now = _now()
    with closing(conn()) as c, c:
        row = c.execute(
            "SELECT product_id FROM video_jobs "
            "WHERE status IN ('Pendente','Falha') AND (next_attempt_at IS NULL OR next_attempt_at<=?) "
            "ORDER BY created_at LIMIT 1",
            (now,),
        ).fetchone()
        if not row:
            return None
        pid = row["product_id"]
        cur = c.execute(
            "UPDATE video_jobs SET status='Processando',locked_at=?,attempts=attempts+1,updated_at=? "
            "WHERE product_id=? AND status IN ('Pendente','Falha') "
            "AND (next_attempt_at IS NULL OR next_attempt_at<=?)",
            (now, now, pid, now),
        )
        return pid if cur.rowcount == 1 else None


def _mark_job(pid, status, video_path=None, error=None, retry=False):
    current = query("SELECT attempts FROM video_jobs WHERE product_id=?", (pid,))
    attempts = current[0]["attempts"] if current else 1
    next_time = None
    if retry:
        delay = min(3600, 30 * (2 ** min(max(attempts - 1, 0), 7)))
        next_time = (datetime.now() + timedelta(seconds=delay)).isoformat(timespec="seconds")
    execute(
        "UPDATE video_jobs SET status=?,video_path=COALESCE(?,video_path),last_error=?,"
        "next_attempt_at=?,locked_at=NULL,updated_at=? WHERE product_id=?",
        (status, str(video_path) if video_path else None, str(error)[:2000] if error else None, next_time, _now(), pid),
    )


def _process_product(pid):
    p = product(pid)
    if not p or p.get("status") != "Ativo":
        _mark_job(pid, "Ignorado", error="Produto não está ativo.")
        return

    pubs = query(
        "SELECT * FROM publications WHERE product_id=? "
        "AND media_type='video' "
        "AND channel IN ('Facebook','Instagram','YouTube') "
        "AND status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY id",
        (pid,),
    )
    if not pubs:
        _mark_job(pid, "Concluído")
        return

    video_path = None
    job = query("SELECT video_path FROM video_jobs WHERE product_id=?", (pid,))
    if job and _valid_video(job[0].get("video_path")):
        video_path = job[0]["video_path"]

    if not video_path:
        for item in pubs:
            if _valid_video(item.get("media_path")):
                video_path = item["media_path"]
                break

    if not video_path:
        photos = [x for x in split_images(p.get("images")) if Path(x).is_file()]
        if not photos:
            raise RuntimeError("Produto sem fotos válidas; adicione imagens antes de gerar o vídeo.")
        caption = next(
            (str(x.get("caption") or "").strip() for x in pubs if x.get("caption")),
            "",
        )
        video_path = generate_product_video(
            product=p,
            caption=caption or p.get("title") or "Confira este produto",
            duration=20,
            template_id="editorial",
        )

    if not _valid_video(video_path):
        raise RuntimeError("O gerador não produziu um MP4 válido dentro de data/videos.")

    for item in pubs:
        if item["status"] not in ELIGIBLE:
            continue

        old_path = item.get("media_path")
        same_video = (
            _valid_video(old_path)
            and Path(old_path).resolve() == Path(video_path).resolve()
        )

        if item["status"] == "Falha" or not same_video:
            next_status = (
                "Rascunho"
                if item["status"] in ("Falha", "Aprovado")
                else item["status"]
            )
            execute(
                "UPDATE publications SET media_path=?,media_type='video',"
                "status=?,error=NULL,approval_sent_at=NULL "
                "WHERE id=? AND media_type='video' AND status=?",
                (str(video_path), next_status, item["id"], item["status"]),
            )

    pending = query(
        "SELECT id FROM publications WHERE product_id=? "
        "AND media_type='video' "
        "AND channel IN ('Facebook','Instagram','YouTube') "
        "AND status IN ('Rascunho','Agendado','Aguardando aprovação') "
        "AND media_path=? "
        "AND (approval_sent_at IS NULL OR status IN ('Rascunho','Agendado')) "
        "ORDER BY id",
        (pid, str(video_path)),
    )

    if pending:
        from modules.approval import send_for_approval

        for item in pending:
            pub_id = item["id"]
            ok, message = send_for_approval(pub_id)
            if not ok:
                raise RuntimeError(message)

            execute(
                "UPDATE publications SET approval_sent_at=? "
                "WHERE id=? AND status='Aguardando aprovação' "
                "AND approval_sent_at IS NULL",
                (_now(), pub_id),
            )
            logger.info("Produto %s: %s", pid, message)

    _mark_job(pid, "Concluído", video_path=video_path)



def recover_stale_jobs(minutes=15):
    cutoff = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    execute(
        "UPDATE video_jobs SET status='Falha',next_attempt_at=NULL,locked_at=NULL,"
        "last_error='Worker interrompido; tarefa liberada para nova tentativa.',updated_at=? "
        "WHERE status='Processando' AND locked_at<?",
        (_now(), cutoff),
    )


def process_cycle():
    recover_stale_jobs()
    added = enqueue_missing_video_jobs()
    processed = 0
    while True:
        pid = _claim_job()
        if pid is None:
            break
        processed += 1
        try:
            _process_product(pid)
        except Exception as exc:
            logger.exception("Falha ao processar vídeo do produto %s", pid)
            _mark_job(pid, "Falha", error=exc, retry=True)
    return {"enqueued": added, "processed": processed}


def run_forever(interval=60):
    init_db()
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Worker de vídeos ativo; verificando a fila a cada %ss.", interval)
    while True:
        try:
            result = process_cycle()
            if result["enqueued"] or result["processed"]:
                logger.info("Ciclo do worker: %s", result)
        except Exception:
            logger.exception("Erro no ciclo do worker de vídeos")
        time.sleep(interval)


def dry_run():
    init_db()
    rows = query(
        "SELECT DISTINCT p.id,p.title FROM products p "
        "JOIN publications x ON x.product_id=p.id "
        "WHERE p.status='Ativo' AND x.media_type='video' "
        "AND x.channel IN ('Facebook','Instagram','YouTube') "
        "AND x.status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY p.id"
    )
    print("Publicações de vídeo elegíveis (sem publicar):")
    for row in rows:
        pubs = query(
            "SELECT id,channel,status,media_path,approval_sent_at FROM publications "
            "WHERE product_id=? AND media_type='video' "
            "AND channel IN ('Facebook','Instagram','YouTube') "
            "ORDER BY id",
            (row["id"],),
        )
        ids = [
            f"#{x['id']} {x['channel']} [{x['status']}]"
            for x in pubs
        ]
        print(f"Produto {row['id']}: {row['title']} — " + "; ".join(ids))
    print("Dry-run não gera vídeos, não envia aprovação e não publica.")

