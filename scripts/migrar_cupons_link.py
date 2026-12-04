from pathlib import Path
import sqlite3

DB = Path("data/fashion_ads.db")

con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row

try:
    con.execute("BEGIN IMMEDIATE")

    cols = {
        row["name"]: row
        for row in con.execute("PRAGMA table_info(coupons)")
    }

    if not cols:
        raise RuntimeError("Tabela coupons não encontrada.")

    needs_rebuild = bool(cols.get("code") and cols["code"]["notnull"])

    if needs_rebuild:
        con.execute("""
            CREATE TABLE coupons_new (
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
            )
        """)

        old_cols = set(cols)
        for name in ("external_id", "redemption_url"):
            if name in old_cols:
                pass

        con.execute("""
            INSERT INTO coupons_new (
                id, code, discount_type, discount_value, discount_label,
                min_purchase, valid_until, conditions, status,
                created_at, updated_at
            )
            SELECT
                id, code, discount_type, discount_value, discount_label,
                min_purchase, valid_until, conditions, status,
                created_at, updated_at
            FROM coupons
        """)

        con.execute("DROP TABLE coupons")
        con.execute("ALTER TABLE coupons_new RENAME TO coupons")

    cols = {
        row["name"]
        for row in con.execute("PRAGMA table_info(coupons)")
    }

    if "external_id" not in cols:
        con.execute("ALTER TABLE coupons ADD COLUMN external_id TEXT")

    if "redemption_url" not in cols:
        con.execute("ALTER TABLE coupons ADD COLUMN redemption_url TEXT")

    con.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_coupon_external_id
        ON coupons(external_id)
        WHERE external_id IS NOT NULL AND external_id <> ''
    """)

    con.commit()
    print("Migração concluída.")
    print("IDs internos e vínculos de publicações preservados.")

except Exception:
    con.rollback()
    raise
finally:
    con.close()
