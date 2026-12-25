"""
Idempotent migration script to import data from the Grocery and Stationery
SQLite databases into the unified multi-tenant StockSphere database.
"""
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from database import get_db, init_db  # noqa: E402

GROCERY_DB = BASE_DIR / "backups" / "grocery_inventory.db.bak"
STATIONERY_DB = BASE_DIR / "backups" / "stationery_inventory.db.bak"


def migrate_shop(source_path: Path, shop_name: str, shop_type: str, owner_email: str):
    if not source_path.exists():
        print(f"[SKIP] Source DB not found: {source_path}")
        return

    src = sqlite3.connect(source_path)
    src.row_factory = sqlite3.Row
    dst = get_db()

    try:
        shop = dst.fetchone("SELECT id FROM shops WHERE email = ?", (owner_email,))
        if shop:
            shop_id = shop["id"]
            print(f"[INFO] Shop '{shop_name}' already exists (id={shop_id}).")
        else:
            shop_id = dst.insert_returning_id(
                "INSERT INTO shops (shop_name, shop_type, owner_name, email) VALUES (?, ?, ?, ?)",
                (shop_name, shop_type, f"{shop_name} Owner", owner_email),
            )
            print(f"[OK] Created shop '{shop_name}' (id={shop_id}).")

        # Migrate users
        for u in src.execute("SELECT * FROM users").fetchall():
            exists = dst.fetchone(
                "SELECT id FROM users WHERE shop_id = ? AND username = ?",
                (shop_id, u["username"]),
            )
            if not exists:
                email = f"{u['username']}+{shop_id}@stocksphere.local"
                dst.execute(
                    """
                    INSERT INTO users (shop_id, username, email, password_hash, full_name, role)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (shop_id, u["username"], email, u["password_hash"], u["full_name"], "admin"),
                )

        # Migrate products
        product_id_map = {}
        for p in src.execute("SELECT * FROM products").fetchall():
            existing = dst.fetchone(
                "SELECT id FROM products WHERE shop_id = ? AND product_code = ?",
                (shop_id, p["product_code"]),
            )
            if existing:
                product_id_map[p["id"]] = existing["id"]
            else:
                unit = p["unit"] if "unit" in p.keys() else "piece"
                expiry = p["expiry_date"] if "expiry_date" in p.keys() else None
                new_pid = dst.insert_returning_id(
                    """
                    INSERT INTO products (shop_id, product_code, name, category, price, stock_quantity, unit, low_stock_threshold, expiry_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shop_id,
                        p["product_code"],
                        p["name"],
                        p["category"],
                        float(p["price"]),
                        float(p["stock_quantity"]),
                        unit,
                        float(p["low_stock_threshold"]),
                        expiry,
                    ),
                )
                product_id_map[p["id"]] = new_pid

        # Migrate sales & sale_items
        for s in src.execute("SELECT * FROM sales").fetchall():
            existing_sale = dst.fetchone(
                "SELECT id FROM sales WHERE shop_id = ? AND bill_number = ?",
                (shop_id, s["bill_number"]),
            )
            if existing_sale:
                continue
            new_sid = dst.insert_returning_id(
                """
                INSERT INTO sales (shop_id, bill_number, customer_name, total_amount, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (shop_id, s["bill_number"], s["customer_name"], float(s["total_amount"]), s["created_at"]),
            )
            items = src.execute("SELECT * FROM sale_items WHERE sale_id = ?", (s["id"],)).fetchall()
            for it in items:
                unit = it["unit"] if "unit" in it.keys() else "piece"
                dst.execute(
                    """
                    INSERT INTO sale_items (shop_id, sale_id, product_id, product_code, product_name, quantity, unit, unit_price, subtotal)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shop_id,
                        new_sid,
                        product_id_map.get(it["product_id"]),
                        it["product_code"],
                        it["product_name"],
                        float(it["quantity"]),
                        unit,
                        float(it["unit_price"]),
                        float(it["subtotal"]),
                    ),
                )

        dst.commit()
        print(f"[DONE] Migration completed for '{shop_name}'.")
    except Exception:
        dst.rollback()
        raise
    finally:
        src.close()
        dst.close()


if __name__ == "__main__":
    init_db()
    migrate_shop(GROCERY_DB, "FreshMart Grocery", "Grocery - Rice & Grains", "freshmart@stocksphere.local")
    migrate_shop(STATIONERY_DB, "Stationery Shop Manager", "Stationery - Notebooks & Paper", "stationery@stocksphere.local")
