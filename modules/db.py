import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / 'data'
DATA.mkdir(exist_ok=True)
DB = DATA / 'fashion_ads.db'


def conn():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with closing(conn()) as c, c:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('''CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, ml_url TEXT, price TEXT,
            description TEXT, category TEXT, sizes TEXT, color TEXT, images TEXT, created_at TEXT,
            status TEXT DEFAULT 'Ativo')''')
        c.execute('''CREATE TABLE IF NOT EXISTS publications(
            id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, channel TEXT, caption TEXT,
            scheduled_at TEXT, status TEXT, external_id TEXT, error TEXT, created_at TEXT,
            published_at TEXT, claimed_at TEXT)''')
        c.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)')
        c.execute('''CREATE TABLE IF NOT EXISTS whatsapp_intake(
            chat_id TEXT PRIMARY KEY, data_json TEXT NOT NULL, missing_json TEXT NOT NULL,
            image_paths TEXT, updated_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS whatsapp_queue(
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, url TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Na fila', batch_id INTEGER, product_id INTEGER,
            pub_ids TEXT, note TEXT, created_at TEXT NOT NULL, updated_at TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS whatsapp_events(
            event_id TEXT PRIMARY KEY, created_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS video_jobs(
            product_id INTEGER PRIMARY KEY, status TEXT NOT NULL DEFAULT 'Pendente',
            video_path TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
            next_attempt_at TEXT, locked_at TEXT, created_at TEXT, updated_at TEXT)''')
        # migração idempotente de bancos criados em versões anteriores
        cols = {r['name'] for r in c.execute('PRAGMA table_info(publications)')}
        for col in ('claimed_at', 'media_path', 'media_type', 'approval_sent_at', 'music_recommendation'):
            if col not in cols:
                c.execute(f'ALTER TABLE publications ADD COLUMN {col} TEXT')
        c.execute(
            "UPDATE publications SET media_type='image' "
            "WHERE media_type IS NULL AND channel IN ('Facebook','Instagram') "
            "AND (media_path IS NULL OR lower(media_path) NOT LIKE '%.mp4')"
        )
        c.execute(
            "UPDATE publications SET media_type='video' "
            "WHERE media_type IS NULL AND channel='YouTube'"
        )
        c.execute(
            "UPDATE publications SET media_type='video' "
            "WHERE media_type IS NULL AND channel IN ('Facebook','Instagram') "
            "AND lower(media_path) LIKE '%.mp4'"
        )
        c.execute('CREATE INDEX IF NOT EXISTS idx_pub_status ON publications(status)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_pub_product ON publications(product_id)')
    try:  # o banco pode guardar o token: só o usuário dono lê/escreve
        os.chmod(DB, 0o600)
    except OSError:
        pass


def query(sql, args=()):
    with closing(conn()) as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql, args=()):
    """Executa e devolve (lastrowid, rowcount)."""
    with closing(conn()) as c, c:
        cur = c.execute(sql, args)
        return cur.lastrowid, cur.rowcount


def run(sql, args=()):
    return execute(sql, args)[0]


def _request_catalog_sync():
    try:
        from modules.catalog_sync import request_catalog_sync
        request_catalog_sync()
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Não foi possível solicitar a sincronização do catálogo"
        )


def save_product(d, pid=None):
    vals = (d['title'], d.get('ml_url', ''), d.get('price', ''), d.get('description', ''),
            d.get('category', ''), d.get('sizes', ''), d.get('color', ''), d.get('images', ''))
    if pid:
        run('UPDATE products SET title=?,ml_url=?,price=?,description=?,category=?,sizes=?,color=?,images=? WHERE id=?',
            vals + (pid,))
        _request_catalog_sync()
        return pid

    new_pid = run(
        'INSERT INTO products(title,ml_url,price,description,category,sizes,color,images,created_at) '
        'VALUES(?,?,?,?,?,?,?,?,?)',
        vals + (datetime.now().isoformat(timespec='seconds'),)
    )
    _request_catalog_sync()
    return new_pid


def products(search='', limit=None):
    sql = "SELECT * FROM products WHERE status='Ativo'"
    args = []
    if search:
        sql += ' AND (title LIKE ? OR category LIKE ?)'
        args = [f'%{search}%', f'%{search}%']
    sql += ' ORDER BY id DESC'
    if limit:
        sql += ' LIMIT ?'
        args.append(limit)
    return query(sql, args)


def product(pid):
    r = query('SELECT * FROM products WHERE id=?', (pid,))
    return r[0] if r else None


def archive(pid):
    _, changed = execute(
        "UPDATE products SET status='Arquivado' WHERE id=? AND status!='Arquivado'",
        (pid,)
    )
    if changed:
        _request_catalog_sync()


def add_publication(
    pid, ch, caption, when=None, *,
    media_path=None, media_type=None, music_recommendation=None
):
    return run(
        "INSERT INTO publications("
        "product_id,channel,caption,scheduled_at,status,created_at,"
        "media_path,media_type,music_recommendation"
        ") VALUES(?,?,?,?,?,?,?,?,?)",
        (
            pid, ch, caption, when,
            "Agendado" if when else "Rascunho",
            datetime.now().isoformat(timespec="seconds"),
            str(media_path) if media_path else None,
            media_type,
            music_recommendation,
        ),
    )



def publications(limit=100):
    return query('SELECT x.*,p.title product_title FROM publications x '
                 'LEFT JOIN products p ON p.id=x.product_id ORDER BY x.id DESC LIMIT ?', (limit,))


def save_platform_drafts(product_id, captions):
    variants = (
        ("Facebook", "image"),
        ("Facebook", "video"),
        ("Instagram", "image"),
        ("Instagram", "video"),
        ("YouTube", "video"),
    )
    now = datetime.now().isoformat(timespec="seconds")
    saved_ids = []

    with closing(conn()) as c, c:
        for channel, media_type in variants:
            caption = captions.get(channel)
            if not isinstance(caption, str) or not caption.strip():
                raise ValueError(f"Texto de {channel} vazio.")

            rows = c.execute(
                "SELECT * FROM publications "
                "WHERE product_id=? AND channel=? AND status<>'Reprovado' "
                "ORDER BY id DESC",
                (product_id, channel),
            ).fetchall()

            candidate = next(
                (r for r in rows if r["media_type"] == media_type),
                None,
            )

            if candidate is None:
                for row in rows:
                    if row["media_type"] is not None:
                        continue
                    legacy_type = (
                        "video"
                        if channel == "YouTube"
                        or (
                            row["media_path"]
                            and str(row["media_path"]).lower().endswith(".mp4")
                        )
                        else "image"
                    )
                    if legacy_type == media_type:
                        candidate = row
                        break

            if candidate is not None:
                pub_id = candidate["id"]

                if candidate["media_type"] is None:
                    c.execute(
                        "UPDATE publications SET media_type=? WHERE id=?",
                        (media_type, pub_id),
                    )

                if candidate["status"] == "Rascunho":
                    c.execute(
                        "UPDATE publications SET caption=?,media_type=?,"
                        "media_path=CASE WHEN ?='image' THEN NULL ELSE media_path END,"
                        "error=NULL WHERE id=?",
                        (caption.strip(), media_type, media_type, pub_id),
                    )

                saved_ids.append(pub_id)
                continue

            cur = c.execute(
                "INSERT INTO publications("
                "product_id,channel,caption,scheduled_at,status,created_at,"
                "media_path,media_type"
                ") VALUES(?,?,?,?,?,?,NULL,?)",
                (
                    product_id, channel, caption.strip(), None,
                    "Rascunho", now, media_type,
                ),
            )
            saved_ids.append(cur.lastrowid)

    return saved_ids


def update_platform_draft_captions(product_id, channel, caption):
    if not isinstance(caption, str) or not caption.strip():
        raise ValueError("O texto não pode ficar vazio.")

    _, count = execute(
        "UPDATE publications SET caption=?,error=NULL "
        "WHERE product_id=? AND channel=? AND status='Rascunho' "
        "AND media_type IN ('image','video')",
        (caption.strip(), product_id, channel),
    )
    return count > 0



def schedule_publication(pid, scheduled_at):
    """Agenda um rascunho existente sem criar uma publicação duplicada."""
    run("UPDATE publications SET status='Agendado',scheduled_at=?,error=NULL WHERE id=? AND status IN ('Rascunho','Falha')",
        (scheduled_at, pid))



def request_publication_approval(pid, scheduled_at=None):
    """Coloca uma publicação na fila de aprovação manual pelo WhatsApp."""
    _, n = execute(
        "UPDATE publications SET status='Aguardando aprovação',scheduled_at=?,"
        "error=NULL,claimed_at=NULL WHERE id=? AND status IN ('Rascunho','Agendado','Falha')",
        (scheduled_at, pid),
    )
    return n == 1


def approve_publication(pid):
    """Aprova somente uma publicação que esteja aguardando aprovação."""
    _, n = execute(
        "UPDATE publications SET status='Aprovado',error=NULL "
        "WHERE id=? AND status='Aguardando aprovação'",
        (pid,),
    )
    return n == 1


def approve_all_pending_publications():
    """Aprova em lote rascunhos, agendamentos e solicitações pendentes."""
    _, count = execute(
        "UPDATE publications SET status='Aprovado',error=NULL,claimed_at=NULL "
        "WHERE status IN ('Rascunho','Agendado','Aguardando aprovação')"
    )
    return count


def reject_publication(pid):
    """Reprova somente uma publicação que esteja aguardando aprovação."""
    _, n = execute(
        "UPDATE publications SET status='Reprovado',error=NULL "
        "WHERE id=? AND status='Aguardando aprovação'",
        (pid,),
    )
    return n == 1


def publication_for_approval(pid):
    rows = query("SELECT * FROM publications WHERE id=?", (pid,))
    return rows[0] if rows else None


def update_publication_caption(pid, caption):
    """Atualiza o texto de um rascunho já salvo."""
    run("UPDATE publications SET caption=?,error=NULL WHERE id=? AND status='Rascunho'", (caption, pid))


def update_publication(pid, status, external_id=None, error=None):
    now = datetime.now().isoformat(timespec='seconds')
    run("UPDATE publications SET status=?,external_id=COALESCE(?,external_id),error=?,"
        "published_at=CASE WHEN ?='Publicado' THEN ? ELSE published_at END WHERE id=?",
        (status, external_id, error, status, now, pid))



def mark_manual_publication(pid):
    """Marca como publicado manualmente somente um anúncio aprovado."""
    now = datetime.now().isoformat(timespec='seconds')
    _, n = execute(
        "UPDATE publications SET status='Publicado',published_at=?,error=NULL "
        "WHERE id=? AND status='Aprovado'",
        (now, pid),
    )
    return n == 1


def claim_publication(pid, channel):
    """Reserva atomicamente a publicação. Só um processo/sessão consegue (evita post duplicado)."""
    now = datetime.now().isoformat(timespec='seconds')
    _, n = execute("UPDATE publications SET status='Publicando',claimed_at=? "
                   "WHERE id=? AND channel=? AND status='Aprovado'", (now, pid, channel))
    return n == 1


def release_stale(minutes=15):
    """Publicações presas em 'Publicando' (app caiu no meio) viram Falha para poderem ser refeitas."""
    from datetime import timedelta
    cutoff = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec='seconds')
    run("UPDATE publications SET status='Falha',error='Interrompida antes de concluir. Confira a Página antes de tentar de novo.' "
        "WHERE status='Publicando' AND claimed_at<?", (cutoff,))


def setting(k, default=''):
    r = query('SELECT value FROM settings WHERE key=?', (k,))
    return r[0]['value'] if r else default


def get_setting(k, default=''):
    return setting(k, default)


def set_setting(k, v):
    run('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, v))


def secret(name):
    """Segredo vindo de variável de ambiente ou de .streamlit/secrets.toml (preferível a guardar no banco)."""
    if os.environ.get(name):
        return os.environ[name]
    p = BASE / '.streamlit' / 'secrets.toml'
    try:
        import tomllib
        if p.is_file():
            return str(tomllib.loads(p.read_text('utf-8')).get(name, ''))
    except Exception:
        pass
    return ''


def stats():
    q = {'products': "SELECT COUNT(*) n FROM products WHERE status='Ativo'",
         'queued': "SELECT COUNT(*) n FROM publications WHERE status='Agendado'",
         'published': "SELECT COUNT(*) n FROM publications WHERE status='Publicado'",
         'failed': "SELECT COUNT(*) n FROM publications WHERE status='Falha'"}
    return {k: query(sql)[0]['n'] for k, sql in q.items()}
