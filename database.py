import secrets
import sqlite3
from typing import Any, Optional

from config import Config

try:
    import psycopg2
    import psycopg2.extras
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False


def is_postgres() -> bool:
    """Return True if DATABASE_URL is configured for PostgreSQL."""
    url = Config.DATABASE_URL.strip()
    return url.startswith("postgres://") or url.startswith("postgresql://")


class DBWrapper:
    """Unified database wrapper supporting PostgreSQL (primary) and SQLite (local fallback)."""

    def __init__(self):
        self.pg = is_postgres()
        if self.pg:
            if not HAS_PSYCOPG2:
                raise RuntimeError("psycopg2-binary is required for PostgreSQL.")
            url = Config.DATABASE_URL.strip()
            if url.startswith("postgres://"):
                url = url.replace("postgres://", "postgresql://", 1)
            self.conn = psycopg2.connect(url)
            self.cursor_factory = psycopg2.extras.RealDictCursor
        else:
            self.conn = sqlite3.connect(Config.SQLITE_FALLBACK_PATH)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self.cursor_factory = None

    def _adapt_sql(self, sql: str) -> str:
        """Convert SQLite '?' placeholders to PostgreSQL '%s' when using Postgres."""
        return sql.replace("?", "%s") if self.pg else sql

    def execute(self, sql: str, params: tuple = ()) -> Any:
        adapted = self._adapt_sql(sql)
        if self.pg:
            cur = self.conn.cursor(cursor_factory=self.cursor_factory)
            cur.execute(adapted, params)
            return cur
        return self.conn.execute(adapted, params)

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[dict]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row else None

    def fetchall(self, sql: str, params: tuple = ()) -> list[dict]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]

    def insert_returning_id(self, sql: str, params: tuple = ()) -> int:
        """Execute an INSERT and return the newly created row ID."""
        if self.pg:
            adapted = self._adapt_sql(sql)
            if "RETURNING" not in adapted.upper():
                adapted = adapted.rstrip().rstrip(";") + " RETURNING id;"
            cur = self.conn.cursor()
            cur.execute(adapted, params)
            return cur.fetchone()[0]
        cur = self.conn.execute(sql, params)
        return cur.lastrowid

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def get_db() -> DBWrapper:
    """Create and return a unified database connection."""
    return DBWrapper()


def seed_default_categories(db: DBWrapper, shop_id: int):
    """Seed default Grocery and Stationery categories for a shop if it has none."""
    existing = db.fetchone("SELECT COUNT(*) AS cnt FROM categories WHERE shop_id = ?", (shop_id,))
    if existing and existing["cnt"] > 0:
        return
    for group_name, names in Config.DEFAULT_CATEGORIES.items():
        for name in names:
            db.execute(
                "INSERT INTO categories (shop_id, name, group_name) VALUES (?, ?, ?)",
                (shop_id, name, group_name),
            )


def generate_qr_code(shop_id: int) -> str:
    """Generate a unique, non-guessable internal StockSphere QR identifier."""
    return f"SSQR-{shop_id}-{secrets.token_hex(6).upper()}"


def init_db():
    """Initialize multi-tenant StockSphere schema in PostgreSQL or SQLite."""
    db = get_db()
    pk = "SERIAL PRIMARY KEY" if db.pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    real_type = "DOUBLE PRECISION" if db.pg else "REAL"
    bool_true = "TRUE" if db.pg else "1"

    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS shops (
            id {pk},
            shop_name TEXT NOT NULL,
            shop_type TEXT NOT NULL DEFAULT 'General Retail',
            owner_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            phone TEXT,
            address TEXT,
            gst_number TEXT,
            logo_path TEXT,
            is_active BOOLEAN NOT NULL DEFAULT {bool_true},
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS users (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            username TEXT NOT NULL,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'cashier',
            is_active BOOLEAN NOT NULL DEFAULT {bool_true},
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(shop_id, username),
            UNIQUE(email)
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS categories (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            group_name TEXT NOT NULL DEFAULT 'Custom',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(shop_id, name)
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS suppliers (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            contact_person TEXT,
            phone TEXT,
            email TEXT,
            address TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS products (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            product_code TEXT NOT NULL,
            barcode TEXT,
            qr_code TEXT,
            name TEXT NOT NULL,
            brand TEXT,
            manufacturer TEXT,
            package_size TEXT,
            description TEXT,
            category TEXT NOT NULL DEFAULT 'General Retail',
            price {real_type} NOT NULL CHECK(price >= 0),
            cost_price {real_type} DEFAULT 0 CHECK(cost_price >= 0),
            stock_quantity {real_type} NOT NULL DEFAULT 0 CHECK(stock_quantity >= 0),
            unit TEXT NOT NULL DEFAULT 'Piece',
            low_stock_threshold {real_type} NOT NULL DEFAULT 5 CHECK(low_stock_threshold >= 0),
            expiry_date TEXT,
            manufacturing_date TEXT,
            batch_number TEXT,
            mrp {real_type},
            supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
            image_url TEXT,
            is_active BOOLEAN NOT NULL DEFAULT {bool_true},
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS sales (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            bill_number TEXT NOT NULL,
            customer_name TEXT NOT NULL DEFAULT 'Walk-in Customer',
            subtotal {real_type} NOT NULL DEFAULT 0 CHECK(subtotal >= 0),
            discount_amount {real_type} NOT NULL DEFAULT 0 CHECK(discount_amount >= 0),
            total_amount {real_type} NOT NULL CHECK(total_amount >= 0),
            payment_method TEXT NOT NULL DEFAULT 'Cash',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(shop_id, bill_number)
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS sale_items (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
            product_id INTEGER NOT NULL REFERENCES products(id),
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            quantity {real_type} NOT NULL CHECK(quantity > 0),
            unit TEXT NOT NULL DEFAULT 'Piece',
            unit_price {real_type} NOT NULL CHECK(unit_price >= 0),
            subtotal {real_type} NOT NULL CHECK(subtotal >= 0)
        );
        """,
        f"""
        CREATE TABLE IF NOT EXISTS stock_movements (
            id {pk},
            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
            product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            quantity {real_type} NOT NULL,
            previous_stock {real_type} NOT NULL,
            new_stock {real_type} NOT NULL,
            note TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        "CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id);",
        "CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(shop_id, barcode);",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_products_qr_code ON products(qr_code);",
        (
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_products_active_code "
            "ON products(shop_id, product_code) WHERE is_active = TRUE;"
            if db.pg
            else "CREATE UNIQUE INDEX IF NOT EXISTS uq_products_active_code "
            "ON products(shop_id, product_code) WHERE is_active = 1;"
        ),
        "CREATE INDEX IF NOT EXISTS idx_categories_shop ON categories(shop_id);",
        "CREATE INDEX IF NOT EXISTS idx_suppliers_shop ON suppliers(shop_id);",
        "CREATE INDEX IF NOT EXISTS idx_stock_movements_product ON stock_movements(shop_id, product_id, created_at);",
        "CREATE INDEX IF NOT EXISTS idx_sales_shop_created ON sales(shop_id, created_at);",
        "CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(shop_id, sale_id);",
    ]

    try:
        for stmt in statements:
            db.execute(stmt)
        # Idempotent migration for existing databases
        if not db.pg:
            existing = {r[1] for r in db.execute("PRAGMA table_info(products)").fetchall()}
            for col, col_type in (
                ("manufacturing_date", "TEXT"),
                ("batch_number", "TEXT"),
                ("mrp", real_type),
                ("qr_code", "TEXT"),
            ):
                if col not in existing:
                    db.execute(f"ALTER TABLE products ADD COLUMN {col} {col_type}")
            sales_cols = {r[1] for r in db.execute("PRAGMA table_info(sales)").fetchall()}
            for col, col_type in (
                ("subtotal", f"{real_type} NOT NULL DEFAULT 0"),
                ("discount_amount", f"{real_type} NOT NULL DEFAULT 0"),
            ):
                if col not in sales_cols:
                    db.execute(f"ALTER TABLE sales ADD COLUMN {col} {col_type}")
            shop_cols = {r[1] for r in db.execute("PRAGMA table_info(shops)").fetchall()}
            for col, col_type in (
                ("gst_number", "TEXT"),
                ("logo_path", "TEXT"),
            ):
                if col not in shop_cols:
                    db.execute(f"ALTER TABLE shops ADD COLUMN {col} {col_type}")

            # Replace unconditional UNIQUE(shop_id, product_code) with partial unique index for active rows
            tbl_row = db.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'products'"
            ).fetchone()
            tbl_sql = (tbl_row[0] if tbl_row else "") or ""
            import re
            if re.search(r"UNIQUE\s*\(\s*shop_id\s*,\s*product_code\s*\)", tbl_sql, re.IGNORECASE):
                db.conn.commit()
                db.execute("PRAGMA foreign_keys = OFF;")
                try:
                    db.execute("BEGIN TRANSACTION;")
                    db.execute(
                        f"""
                        CREATE TABLE products_new (
                            id {pk},
                            shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                            product_code TEXT NOT NULL,
                            barcode TEXT,
                            qr_code TEXT,
                            name TEXT NOT NULL,
                            brand TEXT,
                            manufacturer TEXT,
                            package_size TEXT,
                            description TEXT,
                            category TEXT NOT NULL DEFAULT 'General Retail',
                            price {real_type} NOT NULL CHECK(price >= 0),
                            cost_price {real_type} DEFAULT 0 CHECK(cost_price >= 0),
                            stock_quantity {real_type} NOT NULL DEFAULT 0 CHECK(stock_quantity >= 0),
                            unit TEXT NOT NULL DEFAULT 'Piece',
                            low_stock_threshold {real_type} NOT NULL DEFAULT 5 CHECK(low_stock_threshold >= 0),
                            expiry_date TEXT,
                            manufacturing_date TEXT,
                            batch_number TEXT,
                            mrp {real_type},
                            supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
                            image_url TEXT,
                            is_active BOOLEAN NOT NULL DEFAULT {bool_true},
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                        """
                    )
                    cols = (
                        "id, shop_id, product_code, barcode, qr_code, name, brand, manufacturer, "
                        "package_size, description, category, price, cost_price, stock_quantity, "
                        "unit, low_stock_threshold, expiry_date, manufacturing_date, batch_number, "
                        "mrp, supplier_id, image_url, is_active, created_at, updated_at"
                    )
                    db.execute(f"INSERT INTO products_new ({cols}) SELECT {cols} FROM products;")
                    db.execute("DROP TABLE products;")
                    db.execute("ALTER TABLE products_new RENAME TO products;")
                    db.execute("CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id);")
                    db.execute("CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(shop_id, barcode);")
                    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_products_qr_code ON products(qr_code);")
                    db.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_products_active_code "
                        "ON products(shop_id, product_code) WHERE is_active = 1;"
                    )
                    db.conn.commit()
                except Exception:
                    db.conn.rollback()
                    raise
                finally:
                    db.execute("PRAGMA foreign_keys = ON;")
        else:
            for col, col_type in (
                ("manufacturing_date", "TEXT"),
                ("batch_number", "TEXT"),
                ("mrp", real_type),
                ("qr_code", "TEXT"),
            ):
                db.execute(f"ALTER TABLE products ADD COLUMN IF NOT EXISTS {col} {col_type}")
            for col, col_type in (
                ("subtotal", f"{real_type} NOT NULL DEFAULT 0"),
                ("discount_amount", f"{real_type} NOT NULL DEFAULT 0"),
            ):
                db.execute(f"ALTER TABLE sales ADD COLUMN IF NOT EXISTS {col} {col_type}")
            for col, col_type in (
                ("gst_number", "TEXT"),
                ("logo_path", "TEXT"),
            ):
                db.execute(f"ALTER TABLE shops ADD COLUMN IF NOT EXISTS {col} {col_type}")

            # Protect PostgreSQL constraint/index migration with a fixed advisory lock
            # on the same connection so concurrent startups cannot race.
            advisory_lock_key = 842917365
            db.execute("SELECT pg_advisory_lock(?);", (advisory_lock_key,))
            try:
                # Drop unconditional UNIQUE(shop_id, product_code) constraint in the active schema if present,
                # then ensure the partial unique index for active products exists.
                constraints = db.fetchall(
                    """
                    SELECT c.conname
                    FROM pg_constraint c
                    JOIN pg_class t ON c.conrelid = t.oid
                    JOIN pg_namespace n ON t.relnamespace = n.oid
                    WHERE n.nspname = current_schema()
                      AND t.relname = 'products'
                      AND c.contype = 'u'
                      AND (
                          SELECT array_agg(a.attname::text ORDER BY a.attname::text)
                          FROM unnest(c.conkey) AS k
                          JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k
                      ) = ARRAY['product_code', 'shop_id']
                    """
                )
                for row in constraints:
                    conname = row["conname"].replace('"', '""')
                    db.execute(f'ALTER TABLE products DROP CONSTRAINT IF EXISTS "{conname}";')
                db.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_products_active_code "
                    "ON products(shop_id, product_code) WHERE is_active = TRUE;"
                )
            except Exception:
                # Roll back first so the connection is not left in an aborted
                # transaction state before attempting pg_advisory_unlock().
                db.rollback()
                raise
            finally:
                try:
                    db.execute("SELECT pg_advisory_unlock(?);", (advisory_lock_key,))
                except Exception:
                    # Do not mask the original migration exception; closing the
                    # connection in the outer finally block also releases session locks.
                    pass

        # Backfill unique QR identifiers for any existing products missing one
        missing_qr = db.fetchall(
            "SELECT id, shop_id FROM products WHERE qr_code IS NULL OR qr_code = ''"
        )
        for row in missing_qr:
            for _ in range(5):
                token = generate_qr_code(row["shop_id"])
                clash = db.fetchone("SELECT id FROM products WHERE qr_code = ?", (token,))
                if not clash:
                    db.execute(
                        "UPDATE products SET qr_code = ? WHERE id = ?",
                        (token, row["id"]),
                    )
                    break
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
