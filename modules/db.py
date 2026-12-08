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



def _migrate_coupon_schema(c):
    """Migra cupons antigos sem perder IDs nem associações em publications."""
    info = {row["name"]: row for row in c.execute("PRAGMA table_info(coupons)")}
    if not info:
        return
    code_info = info.get("code")
    if code_info and code_info["notnull"]:
        c.execute("""CREATE TABLE coupons_new(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE,
            external_id TEXT,
            redemption_url TEXT,
            discount_type TEXT NOT NULL DEFAULT 'percent',
            discount_value REAL,
            discount_label TEXT,
            min_purchase REAL,
            valid_until TEXT,
            conditions TEXT,
            status TEXT NOT NULL DEFAULT 'Ativo',
            created_at TEXT,
            updated_at TEXT
        )""")
        fields = [
            "id", "code", "discount_type", "discount_value", "discount_label",
            "min_purchase", "valid_until", "conditions", "status", "created_at", "updated_at"
        ]
        fields.extend(name for name in ("external_id", "redemption_url") if name in info)
        columns = ",".join(fields)
        c.execute(f"INSERT INTO coupons_new({columns}) SELECT {columns} FROM coupons")
        c.execute("DROP TABLE coupons")
        c.execute("ALTER TABLE coupons_new RENAME TO coupons")
        info = {row["name"]: row for row in c.execute("PRAGMA table_info(coupons)")}
    if "external_id" not in info:
        c.execute("ALTER TABLE coupons ADD COLUMN external_id TEXT")
    if "redemption_url" not in info:
        c.execute("ALTER TABLE coupons ADD COLUMN redemption_url TEXT")
    c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_coupon_external_id
                 ON coupons(external_id)
                 WHERE external_id IS NOT NULL AND external_id <> ''""")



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
        # Distingue os links do lote comum dos links associados a um cupom.
        queue_cols = {r['name'] for r in c.execute('PRAGMA table_info(whatsapp_queue)')}
        if 'coupon_id' not in queue_cols:
            c.execute('ALTER TABLE whatsapp_queue ADD COLUMN coupon_id INTEGER')
        c.execute('CREATE INDEX IF NOT EXISTS idx_whatsapp_queue_coupon ON whatsapp_queue(chat_id,coupon_id,status)')
        c.execute('''CREATE TABLE IF NOT EXISTS whatsapp_events(
            event_id TEXT PRIMARY KEY, created_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS video_jobs(
            product_id INTEGER PRIMARY KEY, status TEXT NOT NULL DEFAULT 'Pendente',
            video_path TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
            next_attempt_at TEXT, locked_at TEXT, created_at TEXT, updated_at TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS coupons(
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE,
            discount_type TEXT NOT NULL DEFAULT 'percent', discount_value REAL,
            discount_label TEXT, min_purchase REAL, valid_until TEXT, conditions TEXT,
            status TEXT NOT NULL DEFAULT 'Ativo', created_at TEXT, updated_at TEXT)''')
        # Migração idempotente: mantém IDs dos cupons e coupon_id das publicações.
        _migrate_coupon_schema(c)
        # migração idempotente de bancos criados em versões anteriores
        cols = {r['name'] for r in c.execute('PRAGMA table_info(publications)')}
        for col in ('claimed_at', 'media_path', 'media_type', 'approval_sent_at', 'music_recommendation',
                    'video_options', 'workflow'):
            if col not in cols:
                c.execute(f'ALTER TABLE publications ADD COLUMN {col} TEXT')
        if 'coupon_id' not in cols:
            c.execute('ALTER TABLE publications ADD COLUMN coupon_id INTEGER')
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
        c.execute('CREATE INDEX IF NOT EXISTS idx_pub_coupon ON publications(coupon_id)')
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



def _publication_product_validation(pid):
    """Valida o produto associado a uma publicação antes de aprová-la."""
    p = product(pid)
    if not p:
        return False, "Produto não encontrado."

    from modules.product_validation import validate_social_product

    errors, _ = validate_social_product(
        p,
        BASE,
        BASE / "data" / "images",
    )
    return not errors, "; ".join(errors)


def _publication_validation(publication_id):
    """Valida o produto DA publicação (as funções abaixo recebem o id da publicação, não o do produto)."""
    rows = query('SELECT product_id FROM publications WHERE id=?', (publication_id,))
    if not rows:
        return False, "Publicação não encontrada."
    return _publication_product_validation(rows[0]['product_id'])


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


def save_platform_drafts(product_id, captions, channels=None):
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
            if channels is not None and channel not in channels:
                continue
            caption = captions.get(channel)
            if not isinstance(caption, str) or not caption.strip():
                raise ValueError(f"Texto de {channel} vazio.")

            rows = c.execute(
                "SELECT * FROM publications "
                "WHERE product_id=? AND channel=? AND status<>'Reprovado' "
                "AND coupon_id IS NULL "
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
        "AND media_type IN ('image','video') AND coupon_id IS NULL",
        (caption.strip(), product_id, channel),
    )
    return count > 0



def schedule_publication(pid, scheduled_at):
    """Agenda somente publicações cujo produto passou pela validação."""
    valid, reason = _publication_validation(pid)
    if not valid:
        import logging
        logging.getLogger(__name__).warning(
            "Agendamento bloqueado para publicação %s: %s", pid, reason
        )
        return 0

    return run(
        "UPDATE publications SET status='Agendado',scheduled_at=?,error=NULL "
        "WHERE id=? AND status IN ('Rascunho','Falha')",
        (scheduled_at, pid),
    )



def request_publication_approval(pid, scheduled_at=None):
    """Solicita aprovação somente para produtos com cadastro válido."""
    valid, reason = _publication_validation(pid)
    if not valid:
        import logging
        logging.getLogger(__name__).warning(
            "Solicitação de aprovação bloqueada para publicação %s: %s",
            pid, reason
        )
        return False

    _, n = execute(
        "UPDATE publications SET status='Aguardando aprovação',scheduled_at=?,"
        "error=NULL,claimed_at=NULL WHERE id=? AND status IN ('Rascunho','Agendado','Falha')",
        (scheduled_at, pid),
    )
    return n == 1


def approve_publication(pid):
    """Aprova somente publicação pendente com produto válido."""
    valid, reason = _publication_validation(pid)
    if not valid:
        import logging
        logging.getLogger(__name__).warning(
            "Aprovação bloqueada para publicação %s: %s", pid, reason
        )
        return False

    coupon_reason = coupon_block_reason(pid)
    if coupon_reason:
        import logging
        logging.getLogger(__name__).warning(
            "Aprovação bloqueada para publicação %s: %s", pid, coupon_reason
        )
        return False

    _, n = execute(
        "UPDATE publications SET status='Aprovado',error=NULL "
        "WHERE id=? AND status='Aguardando aprovação'",
        (pid,),
    )
    return n == 1


def approve_all_pending_publications():
    """Aprova em lote somente publicações com produtos válidos."""
    pending = query(
        "SELECT id, product_id FROM publications "
        "WHERE status IN ('Rascunho','Agendado','Aguardando aprovação') "
        "AND (coupon_id IS NULL OR COALESCE(media_path,'')<>'')"
    )

    valid_ids = []
    for row in pending:
        valid, reason = _publication_product_validation(row["product_id"])
        if valid:
            valid_ids.append(row["id"])
        else:
            import logging
            logging.getLogger(__name__).warning(
                "Publicação %s não aprovada: %s", row["id"], reason
            )

    if not valid_ids:
        return 0

    placeholders = ",".join("?" for _ in valid_ids)
    _, count = execute(
        "UPDATE publications SET status='Aprovado',error=NULL,claimed_at=NULL "
        f"WHERE id IN ({placeholders}) "
        "AND status IN ('Rascunho','Agendado','Aguardando aprovação')",
        tuple(valid_ids),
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


def coupon_block_reason(pid):
    """Motivo pelo qual um anúncio com cupom não pode ser aprovado/publicado agora ('' = liberado).

    Cupom inativo, vencido ou sem forma de resgate bloqueia a aprovação e a publicação,
    mesmo que o anúncio tenha sido enviado para aprovação antes de o cupom vencer.
    """
    rows = query("SELECT coupon_id FROM publications WHERE id=?", (pid,))
    cid = rows[0]['coupon_id'] if rows else None
    if not cid:
        return ''
    from modules.coupon_ads import coupon_is_usable
    ok, reason = coupon_is_usable(get_coupon(cid))
    return '' if ok else reason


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


# ----------------------------------------------------------------------------
# Cupons e anúncios com cupom
# ----------------------------------------------------------------------------
def save_coupon(d, cid=None):
    """Cria/atualiza cupom com código digitável opcional e link de resgate."""
    now = datetime.now().isoformat(timespec='seconds')
    code = (d.get('code') or '').strip().upper() or None
    external_id = (str(d.get('external_id') or '').strip() or None)
    redemption_url = (d.get('redemption_url') or '').strip() or None
    # Sem código digitável, o link de resgate será o próprio link de cada produto.
    # Portanto, não exigimos ID externo nem um link de resgate separado no cadastro.
    vals = (
        code, external_id, redemption_url,
        d.get('discount_type') or 'percent', d.get('discount_value'),
        d.get('discount_label') or '', d.get('min_purchase'),
        d.get('valid_until') or None, d.get('conditions') or '',
    )
    try:
        if cid:
            run("""UPDATE coupons SET code=COALESCE(code,?),external_id=?,redemption_url=?,
                   discount_type=?,discount_value=?,discount_label=?,min_purchase=?,valid_until=?,
                   conditions=?,updated_at=? WHERE id=?""",
                (code, external_id, redemption_url) + vals[3:] + (now, cid))
            return cid
        return run("""INSERT INTO coupons(
                   code,external_id,redemption_url,discount_type,discount_value,
                   discount_label,min_purchase,valid_until,conditions,status,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,'Ativo',?,?)""",
                   vals + (now, now))
    except sqlite3.IntegrityError as exc:
        message = str(exc).lower()
        if 'external_id' in message or 'idx_coupon_external_id' in message:
            raise ValueError('Já existe um cupom cadastrado com este ID externo.') from exc
        raise ValueError('Já existe um cupom com este código ou ID externo.') from exc


def list_coupons(only_active=False):
    sql = 'SELECT * FROM coupons'
    if only_active:
        sql += " WHERE status='Ativo'"
    return query(sql + ' ORDER BY id DESC')


def get_coupon(cid):
    if not cid:
        return None
    r = query('SELECT * FROM coupons WHERE id=?', (cid,))
    return r[0] if r else None


def set_coupon_status(cid, status):
    if status not in ('Ativo', 'Inativo'):
        raise ValueError('Status de cupom inválido.')
    run('UPDATE coupons SET status=?,updated_at=? WHERE id=?',
        (status, datetime.now().isoformat(timespec='seconds'), cid))


def coupon_ad_count(cid):
    return query('SELECT COUNT(*) n FROM publications WHERE coupon_id=?', (cid,))[0]['n']


def delete_coupon(cid):
    """Só exclui cupom sem anúncios; com anúncios, o correto é inativar."""
    if coupon_ad_count(cid):
        return False
    _, n = execute('DELETE FROM coupons WHERE id=?', (cid,))
    return n == 1


def coupon_publications(cid):
    return query('SELECT x.*,p.title product_title FROM publications x '
                 'LEFT JOIN products p ON p.id=x.product_id WHERE x.coupon_id=? ORDER BY x.product_id,x.id', (cid,))


def save_coupon_publication(coupon_id, product_id, channel, caption, video_options_json):
    """Cria (ou atualiza o rascunho de) um anúncio com cupom. Devolve (id, 'criado'|'atualizado'|'ignorado').

    Um anúncio já enviado para aprovação, aprovado ou publicado nunca é alterado aqui.
    """
    rows = query("SELECT id,status FROM publications WHERE coupon_id=? AND product_id=? AND channel=? "
                 "AND status<>'Reprovado' ORDER BY id DESC", (coupon_id, product_id, channel))
    if rows:
        row = rows[0]
        if row['status'] not in ('Rascunho', 'Agendado', 'Falha'):
            return row['id'], 'ignorado'
        # texto mudou: mantém o anúncio como imagem do produto
        run("UPDATE publications SET caption=?,video_options=?,media_path=NULL,approval_sent_at=NULL,"
            "status='Rascunho',error=NULL WHERE id=?", (caption.strip(), video_options_json, row['id']))
        return row['id'], 'atualizado'
    new_id = run("INSERT INTO publications(product_id,channel,caption,scheduled_at,status,created_at,"
                 "media_path,media_type,coupon_id,video_options) VALUES(?,?,?,?,?,?,NULL,'image',?,?)",
                 (product_id, channel, caption.strip(), None, 'Rascunho',
                  datetime.now().isoformat(timespec='seconds'), coupon_id, video_options_json))
    return new_id, 'criado'


def update_coupon_publication_caption(pid, caption):
    if not isinstance(caption, str) or not caption.strip():
        raise ValueError('O texto não pode ficar vazio.')
    _, n = execute("UPDATE publications SET caption=?,error=NULL WHERE id=? AND coupon_id IS NOT NULL "
                   "AND status IN ('Rascunho','Agendado','Falha')", (caption.strip(), pid))
    return n == 1


def set_coupon_video(pub_ids, video_path):
    """Associa o MP4 gerado às publicações elegíveis (rascunho, agendado ou falha)."""
    if not pub_ids:
        return 0
    marks = ','.join('?' for _ in pub_ids)
    _, n = execute(f"UPDATE publications SET media_path=?,media_type='video',approval_sent_at=NULL,error=NULL "
                   f"WHERE id IN ({marks}) AND coupon_id IS NOT NULL "
                   f"AND status IN ('Rascunho','Agendado','Falha')", (str(video_path),) + tuple(pub_ids))
    return n


def set_publication_schedule(pub_ids, scheduled_at):
    if not pub_ids:
        return 0
    marks = ','.join('?' for _ in pub_ids)
    _, n = execute(f"UPDATE publications SET scheduled_at=? WHERE id IN ({marks}) "
                   f"AND status IN ('Rascunho','Agendado','Falha')", (scheduled_at,) + tuple(pub_ids))
    return n


def delete_coupon_drafts(pub_ids):
    """Remove apenas rascunhos de anúncios com cupom."""
    if not pub_ids:
        return 0
    marks = ','.join('?' for _ in pub_ids)
    _, n = execute(f"DELETE FROM publications WHERE id IN ({marks}) AND coupon_id IS NOT NULL "
                   f"AND status='Rascunho'", tuple(pub_ids))
    return n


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
