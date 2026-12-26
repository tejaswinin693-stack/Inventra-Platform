from datetime import date, timedelta
import logging
import math
import re
import sqlite3
import time
from urllib.parse import quote
import requests

try:
    import psycopg2
    _INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg2.IntegrityError)
except ImportError:
    _INTEGRITY_ERRORS = (sqlite3.IntegrityError,)

logger = logging.getLogger(__name__)
from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from blueprints.auth import login_required
from blueprints.qr import _ensure_product_qr
from config import Config
from database import generate_qr_code, get_db, seed_default_categories

products_bp = Blueprint("products", __name__)

PER_PAGE = 15


def _parse_product_form(form):
    """Validate and parse product form fields."""
    product_code = form.get("product_code", "").strip().upper()
    name = form.get("name", "").strip()
    barcode = form.get("barcode", "").strip() or None
    brand = form.get("brand", "").strip() or None
    manufacturer = form.get("manufacturer", "").strip() or None
    package_size = form.get("package_size", "").strip() or None
    description = form.get("description", "").strip() or None
    category = form.get("category", "General Retail").strip()
    unit = form.get("unit", "Piece").strip()
    if unit not in Config.MEASUREMENT_UNITS:
        unit = "Piece"
    expiry_date = form.get("expiry_date", "").strip() or None
    manufacturing_date = form.get("manufacturing_date", "").strip() or None
    batch_number = form.get("batch_number", "").strip() or None
    mrp_raw = form.get("mrp", "").strip()
    mrp = None
    if mrp_raw:
        try:
            mrp = float(mrp_raw)
        except ValueError:
            raise ValueError("MRP must be a valid number.")
        if mrp < 0:
            raise ValueError("MRP cannot be negative.")
    image_url = form.get("image_url", "").strip() or None
    supplier_raw = form.get("supplier_id", "").strip()
    supplier_id = int(supplier_raw) if supplier_raw.isdigit() else None

    if not product_code or not name:
        raise ValueError("Product code and product name are required.")

    try:
        cost_price = float(form.get("cost_price", "0") or 0)
        price = float(form.get("price", "0") or 0)
        stock_quantity = float(form.get("stock_quantity", "0") or 0)
        low_stock_threshold = float(form.get("low_stock_threshold", "5") or 5)
    except ValueError:
        raise ValueError("Prices, stock quantity, and threshold must be valid numbers.")

    if cost_price < 0 or price < 0 or stock_quantity < 0 or low_stock_threshold < 0:
        raise ValueError("Prices, stock quantity, and threshold cannot be negative.")

    return {
        "product_code": product_code,
        "barcode": barcode,
        "name": name,
        "brand": brand,
        "manufacturer": manufacturer,
        "package_size": package_size,
        "description": description,
        "category": category,
        "unit": unit,
        "cost_price": round(cost_price, 2),
        "price": round(price, 2),
        "stock_quantity": round(stock_quantity, 3),
        "low_stock_threshold": round(low_stock_threshold, 3),
        "expiry_date": expiry_date,
        "manufacturing_date": manufacturing_date,
        "batch_number": batch_number,
        "mrp": mrp,
        "supplier_id": supplier_id,
        "image_url": image_url,
    }


@products_bp.route("/products")
@login_required
def list_products():
    shop_id = session["shop_id"]
    search = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()
    status = request.args.get("status", "").strip()
    sort = request.args.get("sort", "newest").strip()
    page = max(1, request.args.get("page", 1, type=int))

    today_str = date.today().isoformat()
    soon_7_str = (date.today() + timedelta(days=7)).isoformat()
    soon_30_str = (date.today() + timedelta(days=30)).isoformat()

    db = get_db()
    try:
        seed_default_categories(db, shop_id)
        categories = db.fetchall(
            "SELECT * FROM categories WHERE shop_id = ? ORDER BY group_name, name",
            (shop_id,),
        )

        where_clauses = ["p.shop_id = ?", "p.is_active = ?"]
        params = [shop_id, True]

        if search:
            like = f"%{search}%"
            where_clauses.append("(p.name LIKE ? OR p.product_code LIKE ? OR COALESCE(p.barcode, '') LIKE ?)")
            params.extend([like, like, like])

        if category:
            where_clauses.append("p.category = ?")
            params.append(category)

        if status == "low_stock":
            where_clauses.append("p.stock_quantity > 0 AND p.stock_quantity <= p.low_stock_threshold")
        elif status == "out_of_stock":
            where_clauses.append("p.stock_quantity <= 0")
        elif status == "expired":
            where_clauses.append("p.expiry_date IS NOT NULL AND p.expiry_date != '' AND p.expiry_date < ?")
            params.append(today_str)
        elif status == "expiring_7":
            where_clauses.append("p.expiry_date IS NOT NULL AND p.expiry_date != '' AND p.expiry_date >= ? AND p.expiry_date <= ?")
            params.extend([today_str, soon_7_str])
        elif status == "expiring_30":
            where_clauses.append("p.expiry_date IS NOT NULL AND p.expiry_date != '' AND p.expiry_date >= ? AND p.expiry_date <= ?")
            params.extend([today_str, soon_30_str])

        sort_map = {
            "newest": "p.id DESC",
            "name_asc": "p.name ASC",
            "price_asc": "p.price ASC",
            "price_desc": "p.price DESC",
            "stock_asc": "p.stock_quantity ASC",
            "stock_desc": "p.stock_quantity DESC",
            "expiry_asc": "CASE WHEN p.expiry_date IS NULL OR p.expiry_date = '' THEN 1 ELSE 0 END, p.expiry_date ASC",
        }
        order_by = sort_map.get(sort, "p.id DESC")
        where_sql = " AND ".join(where_clauses)

        total_row = db.fetchone(f"SELECT COUNT(*) AS cnt FROM products p WHERE {where_sql}", tuple(params))
        total_items = total_row["cnt"] if total_row else 0
        total_pages = max(1, math.ceil(total_items / PER_PAGE))
        page = min(page, total_pages)
        offset = (page - 1) * PER_PAGE

        products = db.fetchall(
            f"""
            SELECT p.*, s.name AS supplier_name
            FROM products p
            LEFT JOIN suppliers s ON p.supplier_id = s.id AND s.shop_id = p.shop_id
            WHERE {where_sql}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            tuple(params + [PER_PAGE, offset]),
        )
    finally:
        db.close()

    return render_template(
        "products.html",
        products=products,
        categories=categories,
        search=search,
        selected_category=category,
        selected_status=status,
        selected_sort=sort,
        page=page,
        total_pages=total_pages,
        total_items=total_items,
        today_str=today_str,
        soon_7_str=soon_7_str,
        soon_30_str=soon_30_str,
    )


@products_bp.route("/products/add", methods=["GET", "POST"])
@login_required
def add_product():
    shop_id = session["shop_id"]
    db = get_db()
    try:
        seed_default_categories(db, shop_id)
        categories = db.fetchall("SELECT * FROM categories WHERE shop_id = ? ORDER BY group_name, name", (shop_id,))
        suppliers = db.fetchall("SELECT id, name FROM suppliers WHERE shop_id = ? ORDER BY name", (shop_id,))

        if request.method == "POST":
            try:
                data = _parse_product_form(request.form)
                if data["supplier_id"]:
                    sup = db.fetchone("SELECT id FROM suppliers WHERE id = ? AND shop_id = ?", (data["supplier_id"], shop_id))
                    if not sup:
                        data["supplier_id"] = None

                dup_code = db.fetchone(
                    "SELECT id, name FROM products WHERE shop_id = ? AND product_code = ? AND is_active = ?",
                    (shop_id, data["product_code"], True),
                )
                if dup_code:
                    flash(
                        f"Product code '{data['product_code']}' is already used by active product '{dup_code['name']}'.",
                        "danger",
                    )
                    return render_template(
                        "product_form.html",
                        product=None,
                        categories=categories,
                        suppliers=suppliers,
                        units=Config.MEASUREMENT_UNITS,
                    )

                if data["barcode"]:
                    dup = db.fetchone(
                        "SELECT id, name FROM products WHERE shop_id = ? AND barcode = ? AND is_active = ?",
                        (shop_id, data["barcode"], True),
                    )
                    if dup:
                        flash(f"Barcode '{data['barcode']}' already exists for '{dup['name']}'.", "warning")
                        return redirect(url_for("products.product_detail", product_id=dup["id"]))

                qr_code = generate_qr_code(shop_id)
                db.execute(
                    """
                    INSERT INTO products (
                        shop_id, product_code, barcode, qr_code, name, brand, manufacturer, package_size, description,
                        category, unit, cost_price, price, stock_quantity,
                        low_stock_threshold, expiry_date, manufacturing_date, batch_number, mrp, supplier_id, image_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shop_id, data["product_code"], data["barcode"], qr_code, data["name"],
                        data["brand"], data["manufacturer"], data["package_size"], data["description"],
                        data["category"], data["unit"], data["cost_price"], data["price"],
                        data["stock_quantity"], data["low_stock_threshold"], data["expiry_date"],
                        data["manufacturing_date"], data["batch_number"], data["mrp"],
                        data["supplier_id"], data["image_url"],
                    ),
                )
                db.commit()
                flash(f"Product '{data['name']}' added successfully.", "success")
                return redirect(url_for("products.list_products"))
            except ValueError as ve:
                flash(str(ve), "danger")
            except _INTEGRITY_ERRORS:
                db.rollback()
                logger.exception("IntegrityError while adding product (shop_id=%s, code=%s)", shop_id, request.form.get("product_code"))
                flash("Could not add product. An active product with this code already exists in your shop.", "danger")
            except Exception:
                db.rollback()
                logger.exception("Unexpected error while adding product (shop_id=%s)", shop_id)
                flash("Could not add product due to an unexpected error. Please try again.", "danger")
    finally:
        db.close()

    return render_template(
        "product_form.html",
        product=None,
        categories=categories,
        suppliers=suppliers,
        units=Config.MEASUREMENT_UNITS,
    )


@products_bp.route("/products/<int:product_id>")
@login_required
def product_detail(product_id):
    shop_id = session["shop_id"]
    db = get_db()
    movements = []
    try:
        product = db.fetchone(
            """
            SELECT p.*, s.name AS supplier_name
            FROM products p
            LEFT JOIN suppliers s ON p.supplier_id = s.id AND s.shop_id = p.shop_id
            WHERE p.id = ? AND p.shop_id = ? AND p.is_active = ?
            """,
            (product_id, shop_id, True),
        )
        if product:
            _ensure_product_qr(db, product)
            movements = db.fetchall(
                """
                SELECT m.*, u.full_name AS user_name
                FROM stock_movements m
                LEFT JOIN users u ON m.user_id = u.id AND u.shop_id = m.shop_id
                WHERE m.product_id = ? AND m.shop_id = ?
                ORDER BY m.id DESC
                LIMIT 50
                """,
                (product_id, shop_id),
            )
    finally:
        db.close()

    if not product:
        flash("Product not found.", "warning")
        return redirect(url_for("products.list_products"))

    return render_template(
        "product_detail.html",
        product=product,
        movements=movements,
        today_str=date.today().isoformat(),
    )


@products_bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@login_required
def edit_product(product_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        product = db.fetchone(
            "SELECT * FROM products WHERE id = ? AND shop_id = ? AND is_active = ?",
            (product_id, shop_id, True),
        )
        if not product:
            flash("Product not found.", "warning")
            return redirect(url_for("products.list_products"))

        categories = db.fetchall("SELECT * FROM categories WHERE shop_id = ? ORDER BY group_name, name", (shop_id,))
        suppliers = db.fetchall("SELECT id, name FROM suppliers WHERE shop_id = ? ORDER BY name", (shop_id,))

        if request.method == "POST":
            try:
                data = _parse_product_form(request.form)
                if data["supplier_id"]:
                    sup = db.fetchone("SELECT id FROM suppliers WHERE id = ? AND shop_id = ?", (data["supplier_id"], shop_id))
                    if not sup:
                        data["supplier_id"] = None

                dup_code = db.fetchone(
                    "SELECT id, name FROM products WHERE shop_id = ? AND product_code = ? AND is_active = ? AND id != ?",
                    (shop_id, data["product_code"], True, product_id),
                )
                if dup_code:
                    flash(
                        f"Product code '{data['product_code']}' is already used by active product '{dup_code['name']}'.",
                        "danger",
                    )
                    return render_template(
                        "product_form.html",
                        product=product,
                        categories=categories,
                        suppliers=suppliers,
                        units=Config.MEASUREMENT_UNITS,
                    )

                db.execute(
                    """
                    UPDATE products
                    SET product_code = ?, barcode = ?, name = ?, brand = ?, manufacturer = ?, package_size = ?, description = ?,
                        category = ?, unit = ?, cost_price = ?, price = ?, stock_quantity = ?,
                        low_stock_threshold = ?, expiry_date = ?, manufacturing_date = ?, batch_number = ?, mrp = ?,
                        supplier_id = ?, image_url = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND shop_id = ?
                    """,
                    (
                        data["product_code"], data["barcode"], data["name"], data["brand"],
                        data["manufacturer"], data["package_size"], data["description"],
                        data["category"], data["unit"], data["cost_price"],
                        data["price"], data["stock_quantity"], data["low_stock_threshold"],
                        data["expiry_date"], data["manufacturing_date"], data["batch_number"], data["mrp"],
                        data["supplier_id"], data["image_url"],
                        product_id, shop_id,
                    ),
                )
                db.commit()
                flash(f"Product '{data['name']}' updated.", "success")
                return redirect(url_for("products.product_detail", product_id=product_id))
            except ValueError as ve:
                flash(str(ve), "danger")
            except _INTEGRITY_ERRORS:
                db.rollback()
                logger.exception("IntegrityError while updating product (shop_id=%s, product_id=%s)", shop_id, product_id)
                flash("Could not update product. An active product with this code already exists in your shop.", "danger")
            except Exception:
                db.rollback()
                logger.exception("Unexpected error while updating product (shop_id=%s, product_id=%s)", shop_id, product_id)
                flash("Could not update product due to an unexpected error. Please try again.", "danger")
    finally:
        db.close()

    return render_template(
        "product_form.html",
        product=product,
        categories=categories,
        suppliers=suppliers,
        units=Config.MEASUREMENT_UNITS,
    )


@products_bp.route("/products/<int:product_id>/delete", methods=["POST"])
@login_required
def delete_product(product_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        product = db.fetchone(
            "SELECT id, name FROM products WHERE id = ? AND shop_id = ?",
            (product_id, shop_id),
        )
        if not product:
            flash("Product not found.", "warning")
            return redirect(url_for("products.list_products"))

        db.execute(
            "UPDATE products SET is_active = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND shop_id = ?",
            (False, product_id, shop_id),
        )
        db.commit()
        flash(f"Product '{product['name']}' deleted.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not delete product: {exc}", "danger")
    finally:
        db.close()

    return redirect(url_for("products.list_products"))


@products_bp.route("/categories", methods=["GET", "POST"])
@login_required
def manage_categories():
    shop_id = session["shop_id"]
    db = get_db()
    try:
        seed_default_categories(db, shop_id)
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            group_name = request.form.get("group_name", "Custom").strip() or "Custom"
            if not name:
                flash("Category name is required.", "danger")
            else:
                try:
                    db.execute(
                        "INSERT INTO categories (shop_id, name, group_name) VALUES (?, ?, ?)",
                        (shop_id, name, group_name),
                    )
                    db.commit()
                    flash(f"Category '{name}' added.", "success")
                except Exception:
                    db.rollback()
                    flash(f"Category '{name}' already exists.", "warning")

        categories = db.fetchall(
            "SELECT * FROM categories WHERE shop_id = ? ORDER BY group_name, name",
            (shop_id,),
        )
    finally:
        db.close()

    return render_template("categories.html", categories=categories)


@products_bp.route("/categories/<int:category_id>/delete", methods=["POST"])
@login_required
def delete_category(category_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        db.execute("DELETE FROM categories WHERE id = ? AND shop_id = ?", (category_id, shop_id))
        db.commit()
        flash("Category deleted.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not delete category: {exc}", "danger")
    finally:
        db.close()
    return redirect(url_for("products.manage_categories"))


def _infer_unit(package_size: str) -> str:
    """Infer a StockSphere measurement unit from a package size string."""
    if not package_size:
        return "Piece"
    low = package_size.lower()
    if "kg" in low or "kilogram" in low:
        return "Kilogram"
    if "g" in low and "kg" not in low:
        return "Gram"
    if "ml" in low:
        return "Millilitre"
    if "l" in low or "litre" in low or "liter" in low:
        return "Litre"
    return "Packet"


_LOOKUP_CACHE = {}
_LOOKUP_CACHE_MAX = 500
_LOOKUP_FOUND_TTL = 86400      # 24 hours
_LOOKUP_NOT_FOUND_TTL = 600    # 10 minutes
_LOOKUP_TIMEOUT = (3.5, 5.0)   # (connect, read) seconds
_LOOKUP_HEADERS = {"User-Agent": "StockSphere/1.0 (Inventory Management; contact: admin@stocksphere.local)"}
_BARCODE_RE = re.compile(r"^[A-Za-z0-9\-_.]{4,64}$")
_NUMERIC_GTIN_RE = re.compile(r"^\d{8,14}$")


def _cache_get(barcode: str):
    entry = _LOOKUP_CACHE.get(barcode)
    if not entry:
        return None
    expires_at, payload = entry
    if time.time() > expires_at:
        _LOOKUP_CACHE.pop(barcode, None)
        return None
    return payload


def _cache_set(barcode: str, payload: dict, ttl: int) -> None:
    if len(_LOOKUP_CACHE) >= _LOOKUP_CACHE_MAX:
        # Remove earliest expiring entry (simple FIFO/min eviction)
        oldest_key = min(_LOOKUP_CACHE, key=lambda k: _LOOKUP_CACHE[k][0])
        _LOOKUP_CACHE.pop(oldest_key, None)
    _LOOKUP_CACHE[barcode] = (time.time() + ttl, payload)


def _query_open_facts(url: str, source_name: str):
    """Query an Open*Facts API endpoint.

    Returns (product_dict_or_none, error_reason_or_none).
    HTTP 404 and status=0 are definitive 'not found' misses (NOT service errors).
    """
    try:
        resp = requests.get(url, headers=_LOOKUP_HEADERS, timeout=_LOOKUP_TIMEOUT)
    except requests.Timeout:
        return None, f"{source_name}: timeout"
    except requests.RequestException as exc:
        return None, f"{source_name}: network_error ({type(exc).__name__})"

    if resp.status_code == 404:
        return None, None
    if resp.status_code == 429:
        return None, f"{source_name}: rate_limited (429)"
    if resp.status_code >= 500:
        return None, f"{source_name}: server_error ({resp.status_code})"
    if resp.status_code >= 400:
        return None, None

    try:
        payload = resp.json()
    except ValueError:
        return None, f"{source_name}: invalid_json"

    if not isinstance(payload, dict):
        return None, f"{source_name}: invalid_response"

    if payload.get("status") != 1 or not isinstance(payload.get("product"), dict):
        return None, None

    p = payload["product"]
    name = (
        p.get("product_name")
        or p.get("product_name_en")
        or p.get("generic_name")
        or p.get("generic_name_en")
        or p.get("abbreviated_product_name")
        or ""
    ).strip()
    if not name:
        return None, None

    pkg = (p.get("quantity") or "").strip()
    return {
        "name": name,
        "brand": (p.get("brands") or "").split(",")[0].strip(),
        "manufacturer": (p.get("manufacturing_places") or "").strip(),
        "category": (p.get("categories") or "").split(",")[0].strip(),
        "description": (p.get("generic_name") or p.get("generic_name_en") or p.get("ingredients_text") or "").strip()[:300],
        "image_url": (p.get("image_front_url") or p.get("image_url") or "").strip(),
        "package_size": pkg,
        "unit": _infer_unit(pkg),
        "source": source_name,
    }, None


def _query_upcitemdb(barcode: str):
    """Query UPCitemdb trial endpoint as a fallback provider.

    Returns (product_dict_or_none, error_reason_or_none).
    """
    url = f"https://api.upcitemdb.com/prod/trial/lookup?upc={quote(barcode, safe='')}"
    try:
        resp = requests.get(url, headers=_LOOKUP_HEADERS, timeout=_LOOKUP_TIMEOUT)
    except requests.Timeout:
        return None, "UPCitemdb: timeout"
    except requests.RequestException as exc:
        return None, f"UPCitemdb: network_error ({type(exc).__name__})"

    if resp.status_code == 404:
        return None, None
    if resp.status_code == 429:
        return None, "UPCitemdb: rate_limited (429)"
    if resp.status_code >= 500:
        return None, f"UPCitemdb: server_error ({resp.status_code})"
    if resp.status_code >= 400:
        return None, None

    try:
        payload = resp.json()
    except ValueError:
        return None, "UPCitemdb: invalid_json"

    if not isinstance(payload, dict):
        return None, "UPCitemdb: invalid_response"

    items = payload.get("items")
    if not isinstance(items, list) or not items:
        return None, None

    item = items[0] if isinstance(items[0], dict) else {}
    name = (item.get("title") or "").strip()
    if not name:
        return None, None

    images = item.get("images") if isinstance(item.get("images"), list) else []
    image_url = str(images[0]).strip() if images else ""
    pkg = str(item.get("size") or "").strip()
    return {
        "name": name,
        "brand": str(item.get("brand") or "").strip(),
        "manufacturer": "",
        "category": str(item.get("category") or "").strip(),
        "description": str(item.get("description") or "").strip()[:300],
        "image_url": image_url,
        "package_size": pkg,
        "unit": _infer_unit(pkg),
        "source": "UPCitemdb",
    }, None

_MONTH_MAP = {
    "JAN": "01", "FEB": "02", "MAR": "03", "APR": "04",
    "MAY": "05", "JUN": "06", "JUL": "07", "AUG": "08",
    "SEP": "09", "SEPT": "09", "OCT": "10", "NOV": "11", "DEC": "12",
}


def _normalize_date_str(raw: str):
    """Parse common printed dates into (YYYY-MM-DD, uncertain)."""
    s = re.sub(r"\s+", " ", raw.strip().upper())

    def _safe_date(y: int, mo: int, d: int):
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None

    # YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s)
    if m:
        iso = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso:
            return iso, False

    # DD-MM-YYYY / DD/MM/YYYY / DD.MM.YY
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s)
    if m:
        iso = _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if iso:
            return iso, False

    # DD MMM YYYY / DD-MMM-YY
    m = re.match(r"^(\d{1,2})[\s\-/.]*([A-Z]{3,4})[\s\-/.]*(\d{2,4})$", s)
    if m and m.group(2) in _MONTH_MAP:
        iso = _safe_date(int(m.group(3)), int(_MONTH_MAP[m.group(2)]), int(m.group(1)))
        if iso:
            return iso, False

    # MM/YYYY / MM.YY (day unknown -> mark uncertain)
    m = re.match(r"^(\d{1,2})[-/.](\d{2,4})$", s)
    if m:
        iso = _safe_date(int(m.group(2)), int(m.group(1)), 1)
        if iso:
            return iso, True

    # MMM YYYY / MMM-YY (day unknown -> mark uncertain)
    m = re.match(r"^([A-Z]{3,4})[\s\-/.]*(\d{2,4})$", s)
    if m and m.group(1) in _MONTH_MAP:
        iso = _safe_date(int(m.group(2)), int(_MONTH_MAP[m.group(1)]), 1)
        if iso:
            return iso, True

    return None, False


def parse_package_ocr_text(text: str):
    """Extract manufacturing_date, expiry_date, batch_number, mrp, and package_size from OCR text."""
    result = {
        "manufacturing_date": None,
        "expiry_date": None,
        "batch_number": None,
        "mrp": None,
        "package_size": None,
        "needs_verification": [],
        "raw_text_preview": "",
    }
    if not text:
        return result

    cleaned = re.sub(r"[ \t]+", " ", text.replace("\r", "\n")).strip()
    result["raw_text_preview"] = cleaned[:240]

    date_pat = (
        r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
        r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"
        r"|\d{1,2}[\s\-/.]*[A-Za-z]{3,4}[\s\-/.]*\d{2,4}"
        r"|\d{1,2}[-/.]\d{2,4}"
        r"|[A-Za-z]{3,4}[\s\-/.]*\d{2,4})"
    )

    mfg_match = re.search(
        rf"(?:MFG|MFD|PKD|PACKED|DOM)(?:\s+(?:DATE|DT\.?|ON))?(?:\s+OF\s+MFG)?\s*[:.\-#]?\s*{date_pat}",
        cleaned,
        re.I,
    )
    if mfg_match:
        norm, uncertain = _normalize_date_str(mfg_match.group(1))
        if norm:
            result["manufacturing_date"] = norm
            if uncertain:
                result["needs_verification"].append("manufacturing_date")

    exp_match = re.search(
        rf"(?:EXP(?:IRY)?|USE\s+BY|BEST\s+BEFORE)(?:\s+(?:DATE|DT\.?|ON))?\s*[:.\-#]?\s*{date_pat}",
        cleaned,
        re.I,
    )
    if exp_match:
        norm, uncertain = _normalize_date_str(exp_match.group(1))
        if norm:
            result["expiry_date"] = norm
            if uncertain:
                result["needs_verification"].append("expiry_date")

    batch_match = re.search(
        r"(?:BATCH(?:\s*(?:NO\.?|NUMBER|#))?|B\.?\s*NO\.?|LOT(?:\s*(?:NO\.?|NUMBER|#))?)\s*[:.\-#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{1,23})",
        cleaned,
        re.I,
    )
    if batch_match:
        result["batch_number"] = batch_match.group(1).strip().strip(".,;:")

    mrp_match = re.search(
        r"(?:M\.?\s*R\.?\s*P\.?|MAX\.?\s*RETAIL\s*PRICE)(?:\s*\([^)]{0,40}\))?\s*[:.\-]?\s*(?:RS\.?|INR|₹|R)?\s*(\d+(?:\.\d{1,2})?)\s*(?:/-)?",
        cleaned,
        re.I,
    )
    if mrp_match:
        result["mrp"] = mrp_match.group(1)

    qty_match = re.search(
        r"(?:NET\s*(?:WT\.?|WEIGHT|QTY\.?|QUANTITY|VOL\.?|VOLUME|CONT\.?)\s*[:.\-]?\s*)?(\d+(?:\.\d+)?\s*(?:kg|kgs|g|gm|gms|grams?|l|ltr|litre|liters?|ml|pcs|pieces|tablets|caps))\b",
        cleaned,
        re.I,
    )
    if qty_match:
        result["package_size"] = re.sub(r"\s+", " ", qty_match.group(1).strip())

    return result


@products_bp.route("/api/products/parse-ocr", methods=["POST"])
@login_required
def parse_ocr():
    """Parse OCR-extracted package label text into structured product fields."""
    payload = request.get_json(silent=True) or {}
    text = (payload.get("text") or "").strip()
    if not text:
        return jsonify({"status": "error", "message": "No OCR text provided."}), 400
    parsed = parse_package_ocr_text(text)
    return jsonify({"status": "ok", "extracted": parsed})


@products_bp.route("/api/products/lookup")
@login_required
def lookup_barcode():
    """Check shop-scoped duplicate barcode, then query external product databases with fallbacks."""
    barcode = request.args.get("barcode", "").strip()
    if not barcode:
        return jsonify({"status": "error", "message": "Barcode is required."}), 400
    if not _BARCODE_RE.match(barcode):
        return jsonify({"status": "error", "barcode": barcode, "message": "Invalid barcode format."}), 400

    shop_id = session["shop_id"]
    db = get_db()
    try:
        existing = db.fetchone(
            """
            SELECT id, name, product_code, stock_quantity, unit
            FROM products
            WHERE shop_id = ? AND barcode = ? AND is_active = ?
            """,
            (shop_id, barcode, True),
        )
        if existing:
            return jsonify({"status": "duplicate", "barcode": barcode, "product": existing})
    finally:
        db.close()

    # Reject all-zero dummy barcodes and skip external GTIN APIs for non-numeric codes (e.g., internal SKUs/QR text)
    if set(barcode) == {"0"} or not _NUMERIC_GTIN_RE.match(barcode):
        return jsonify({
            "status": "not_found",
            "barcode": barcode,
            "message": "Product not found in barcode database. Please enter details manually.",
            "providers_checked": [],
        })

    cached_entry = _cache_get(barcode)
    if cached_entry is not None:
        resp_body = dict(cached_entry)
        resp_body["cached"] = True
        return jsonify(resp_body)

    encoded_bc = quote(barcode, safe="")
    providers = [
        ("Open Food Facts", lambda: _query_open_facts(f"https://world.openfoodfacts.org/api/v2/product/{encoded_bc}.json", "Open Food Facts")),
        ("Open Products Facts", lambda: _query_open_facts(f"https://world.openproductsfacts.org/api/v2/product/{encoded_bc}.json", "Open Products Facts")),
        ("Open Beauty Facts", lambda: _query_open_facts(f"https://world.openbeautyfacts.org/api/v2/product/{encoded_bc}.json", "Open Beauty Facts")),
        ("UPCitemdb", lambda: _query_upcitemdb(barcode)),
    ]

    providers_checked = []
    provider_errors = []
    for name, fn in providers:
        providers_checked.append(name)
        data, err = fn()
        if data:
            result_body = {
                "status": "found",
                "barcode": barcode,
                "product": data,
                "source": data.get("source") or name,
                "providers_checked": providers_checked,
                "cached": False,
            }
            _cache_set(barcode, result_body, _LOOKUP_FOUND_TTL)
            return jsonify(result_body)
        if err:
            provider_errors.append(err)

    # All providers failed transiently -> genuinely unavailable
    if len(provider_errors) == len(providers):
        return jsonify({
            "status": "unavailable",
            "barcode": barcode,
            "message": "Lookup service unavailable. Please enter details manually.",
            "providers_checked": providers_checked,
            "provider_errors": provider_errors,
        }), 503

    not_found_body = {
        "status": "not_found",
        "barcode": barcode,
        "message": "Product not found in barcode database. Please enter details manually.",
        "providers_checked": providers_checked,
    }
    if provider_errors:
        not_found_body["partial_error"] = True
        not_found_body["provider_errors"] = provider_errors
    else:
        _cache_set(barcode, not_found_body, _LOOKUP_NOT_FOUND_TTL)

    return jsonify(not_found_body)
