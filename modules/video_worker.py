"""Worker contínuo de vídeos. Gera MP4 e solicita aprovação; nunca publica.

Anúncios com cupom (coupon_id preenchido) são ignorados aqui: têm vídeo, texto e aprovação próprios
(modules/coupon_ads.py), disparados manualmente na página “Anúncios com cupom”.
"""
from __future__ import annotations

import logging
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from modules.db import BASE, add_publication, conn, execute, init_db, product, query
from modules.images import split_images
from modules.video_generator import generate_product_video
from modules.music_library import select_music
from modules.music_recommender import recommend_music
from modules.product_validation import validate_social_product

logger = logging.getLogger("fashion_ads_video_worker")
VIDEO_DIR = (BASE / "data" / "videos").resolve()
ELIGIBLE = ("Rascunho", "Agendado", "Aguardando aprovação", "Aprovado", "Falha")
VIDEO_CHANNELS = ("Facebook", "Instagram", "YouTube")
MAX_JOBS_PER_CYCLE = 1  # evita renderizações consecutivas sem intervalo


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


def ensure_video_drafts():
    """Garante rascunhos de vídeo (Facebook, Instagram, YouTube) para todo produto ativo com foto.

    Produtos que já tiveram qualquer publicação de vídeo (inclusive reprovada) não são recriados.
    """
    rows = query(
        "SELECT p.* FROM products p "
        "WHERE p.status='Ativo' AND COALESCE(p.images,'')<>'' "
        "AND NOT EXISTS (SELECT 1 FROM publications x WHERE x.product_id=p.id "
        "AND x.media_type='video' AND x.channel IN ('Facebook','Instagram','YouTube') "
        "AND x.coupon_id IS NULL) "
        "ORDER BY p.id"
    )
    created = 0
    for p in rows:
        errors, _ = validate_social_product(
            p, BASE, BASE / "data" / "images"
        )
        if errors:
            logger.warning(
                "Produto %s não receberá rascunhos de vídeo: %s",
                p["id"], "; ".join(errors)
            )
            continue
        fallback = " ".join(x for x in (p.get("title"), p.get("price")) if x).strip() or "Confira este produto"
        for channel in VIDEO_CHANNELS:
            prev = query(
                "SELECT caption FROM publications WHERE product_id=? AND channel=? "
                "AND COALESCE(caption,'')<>'' ORDER BY id DESC LIMIT 1",
                (p["id"], channel),
            )
            add_publication(p["id"], channel, prev[0]["caption"] if prev else fallback,
                            media_type="video")
        created += 1
        logger.info("Produto %s sem vídeo: rascunhos de vídeo criados.", p["id"])
    return created


def enqueue_missing_video_jobs():
    ensure_video_drafts()
    rows = query(
        "SELECT DISTINCT p.id FROM products p "
        "JOIN publications x ON x.product_id=p.id "
        "WHERE p.status='Ativo' AND x.media_type='video' AND x.coupon_id IS NULL "
        "AND COALESCE(x.workflow,'')<>'meme' "
        "AND x.channel IN ('Facebook','Instagram','YouTube') "
        "AND x.status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY p.id"
    )
    queued = 0

    for row in rows:
        pid = row["id"]
        p = product(pid)
        errors, _ = validate_social_product(
            p, BASE, BASE / "data" / "images"
        )
        if errors:
            logger.warning(
                "Tarefa de vídeo não enfileirada para produto %s: %s",
                pid, "; ".join(errors)
            )
            continue

        pubs = query(
            "SELECT status,media_path,approval_sent_at FROM publications "
            "WHERE product_id=? AND media_type='video' AND coupon_id IS NULL "
            "AND COALESCE(workflow,'')<>'meme' "
            "AND channel IN ('Facebook','Instagram','YouTube') "
            "AND status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha')",
            (pid,),
        )

        needs = any(
            (not _valid_video(r.get("media_path")))
            or (r["status"] == "Aguardando aprovação" and not r.get("approval_sent_at"))
            or r["status"] in ("Rascunho", "Agendado")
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
    errors, _ = validate_social_product(
        p, BASE, BASE / "data" / "images"
    )
    if errors:
        reason = "; ".join(errors)
        _mark_job(pid, "Ignorado", error=reason)
        logger.warning(
            "Geração de vídeo bloqueada para produto %s: %s", pid, reason
        )
        return []

    pubs = query(
        "SELECT * FROM publications WHERE product_id=? "
        "AND media_type='video' AND coupon_id IS NULL "
        "AND COALESCE(workflow,'')<>'meme' "
        "AND channel IN ('Facebook','Instagram','YouTube') "
        "AND status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY id",
        (pid,),
    )
    if not pubs:
        _mark_job(pid, "Concluído")
        return []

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
        # Recomenda e seleciona uma faixa da biblioteca musical local.
        music_recommendations = None

        try:
            music_recommendations = recommend_music(
                p,
                duration=20,
                goal="Venda",
            )
            music = select_music(
                music_recommendations,
                VIDEO_CHANNELS,
            )
            logger.info(
                "Produto %s: música selecionada pela IA: %s",
                pid,
                music["name"],
            )
        except Exception as exc:
            logger.warning(
                "Produto %s: recomendação musical indisponível (%s). "
                "Usando seleção padrão da biblioteca local.",
                pid,
                exc,
            )
            music = select_music({}, VIDEO_CHANNELS)

        video_path = generate_product_video(
            product=p,
            caption=caption or p.get("title") or "Confira este produto",
            duration=20,
            template_id="editorial",
            music_path=music["path"],
        )

        logger.info(
            "Produto %s: vídeo gerado com música %s.",
            pid,
            music["name"],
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

        if not same_video:
            # Publicações liberadas automaticamente continuam Aprovadas.
            # Somente itens que estavam em Falha voltam para Rascunho.
            next_status = (
                "Rascunho"
                if item["status"] == "Falha"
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
        "AND media_type='video' AND coupon_id IS NULL "
        "AND channel IN ('Facebook','Instagram','YouTube') "
        "AND status IN ('Rascunho','Agendado','Aguardando aprovação') "
        "AND media_path=? "
        "AND (approval_sent_at IS NULL OR status IN ('Rascunho','Agendado')) "
        "ORDER BY id",
        (pid, str(video_path)),
    )

    sent_ids = []
    if pending:
        from modules.approval import send_group_for_approval

        pub_ids = [item["id"] for item in pending]
        ok, message = send_group_for_approval(pub_ids)
        if not ok:
            raise RuntimeError(message)
        for pub_id in pub_ids:
            execute(
                "UPDATE publications SET approval_sent_at=? "
                "WHERE id=? AND status='Aguardando aprovação' "
                "AND approval_sent_at IS NULL",
                (_now(), pub_id),
            )
        sent_ids = pub_ids
        logger.info("Produto %s: %s", pid, message)

    _mark_job(pid, "Concluído", video_path=video_path)
    return sent_ids



def recover_stale_jobs(minutes=15):
    cutoff = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    execute(
        "UPDATE video_jobs SET status='Falha',next_attempt_at=NULL,locked_at=NULL,"
        "last_error='Worker interrompido; tarefa liberada para nova tentativa.',updated_at=? "
        "WHERE status='Processando' AND locked_at<?",
        (_now(), cutoff),
    )


def _send_cycle_summary(sent_ids):
    """Uma única mensagem fechando o lote de vídeos enviados neste ciclo."""
    if len(sent_ids) < 2:
        return
    from modules import waha
    from modules.approval import approval_chat

    chat = approval_chat()
    if not chat:
        return
    ids = " ".join(str(i) for i in sorted(sent_ids))
    text = (f"🏁 *{len(sent_ids)} anúncio(s) de vídeo* aguardando aprovação.\n\n"
            f"✅ *APROVAR {ids}*\n❌ *REPROVAR {ids}*\n\n"
            "Ou *APROVAR TUDO* para aprovar todo o último lote, vídeos incluídos.")
    try:
        waha.send_text(chat, text)
    except Exception:
        logger.exception("Não consegui enviar o resumo dos vídeos")


def process_cycle():
    recover_stale_jobs()
    added = enqueue_missing_video_jobs()
    processed = 0
    sent_ids = []
    while processed < MAX_JOBS_PER_CYCLE:
        pid = _claim_job()
        if pid is None:
            break
        processed += 1
        try:
            sent_ids += _process_product(pid) or []
        except Exception as exc:
            logger.exception("Falha ao processar vídeo do produto %s", pid)
            _mark_job(pid, "Falha", error=exc, retry=True)
    _send_cycle_summary(sent_ids)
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
        "WHERE p.status='Ativo' AND x.media_type='video' AND x.coupon_id IS NULL "
        "AND COALESCE(x.workflow,'')<>'meme' "
        "AND x.channel IN ('Facebook','Instagram','YouTube') "
        "AND x.status IN ('Rascunho','Agendado','Aguardando aprovação','Aprovado','Falha') "
        "ORDER BY p.id"
    )
    print("Publicações de vídeo elegíveis (sem publicar):")
    for row in rows:
        pubs = query(
            "SELECT id,channel,status,media_path,approval_sent_at FROM publications "
            "WHERE product_id=? AND media_type='video' AND coupon_id IS NULL "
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

