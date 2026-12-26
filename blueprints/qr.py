import io
import re
from urllib.parse import urlparse

from flask import (
    Blueprint,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
import qrcode

from blueprints.auth import login_required
from config import Config
from database import generate_qr_code, get_db

qr_bp = Blueprint("qr", __name__)

QR_TOKEN_RE = re.compile(r"^SSQR-\d+-[A-F0-9]{12}$")
VALID_STOCK_ACTIONS = {"stock_in", "stock_out", "set_stock"}


def _extract_qr_token(raw: str) -> str:
    """Extract a normalized StockSphere QR token from raw text or a scanned URL."""
    value = (raw or "").strip()
    if not value:
        return ""
    if "://" in value or value.startswith("/qr/"):
        path = urlparse(value).path if "://" in value else value
        match = re.search(r"/qr/([^/?#]+)", path)
        if match:
            value = match.group(1)
    return value.strip().upper()


def _ensure_product_qr(db, product: dict) -> str:
    """Ensure the given product row has a unique persisted qr_code."""
    existing = (product.get("qr_code") or "").strip()
    if existing:
        return existing
    for _ in range(5):
        token = generate_qr_code(product["shop_id"])
        clash = db.fetchone("SELECT id FROM products WHERE qr_code = ?", (token,))
        if not clash:
            db.execute(
                "UPDATE products SET qr_code = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND shop_id = ?",
                (token, product["id"], product["shop_id"]),
            )
            db.commit()
            product["qr_code"] = token
            return token
    raise RuntimeError("Could not allocate a unique QR code identifier.")


def _build_qr_png_bytes(data: str) -> io.BytesIO:
    """Render a crisp PNG QR code into an in-memory BytesIO buffer."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=3,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def _resolve_qr(raw_code: str, shop_id: int):
    """Resolve a QR code with strict shop-level tenant isolation.

    Returns (status, product_or_none, message).
    Never leaks another shop's product details.
    """
    token = _extract_qr_token(raw_code)
    if not token or not QR_TOKEN_RE.match(token):
        return "invalid", None, "Invalid or unrecognized Inventra QR code."

    db = get_db()
    try:
        row = db.fetchone(
            "SELECT id, shop_id, name, product_code, stock_quantity, unit, is_active, qr_code FROM products WHERE qr_code = ?",
            (token,),
        )
    finally:
        db.close()

    if not row:
        return "not_found", None, "No product matches this QR code."
    if row["shop_id"] != shop_id:
        return "unauthorized", None, "Access denied: this QR code does not belong to your shop."
    if not row["is_active"]:
        return "deleted", None, "This product has been deleted and is no longer active."
    return "ok", row, "Product found."


@qr_bp.route("/products/<int:product_id>/qr")
@login_required
def product_qr_image(product_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        product = db.fetchone(
            "SELECT id, shop_id, product_code, qr_code FROM products WHERE id = ? AND shop_id = ? AND is_active = ?",
            (product_id, shop_id, True),
        )
        if not product:
            return Response("Product not found.", status=404)
        token = _ensure_product_qr(db, product)
    finally:
        db.close()

    buf = _build_qr_png_bytes(token)
    return send_file(buf, mimetype="image/png", max_age=3600)


@qr_bp.route("/products/<int:product_id>/qr/download")
@login_required
def download_product_qr(product_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        product = db.fetchone(
            "SELECT id, shop_id, product_code, qr_code FROM products WHERE id = ? AND shop_id = ? AND is_active = ?",
            (product_id, shop_id, True),
        )
        if not product:
            flash("Product not found.", "warning")
            return redirect(url_for("products.list_products"))
        token = _ensure_product_qr(db, product)
    finally:
        db.close()

    safe_code = re.sub(r"[^A-Za-z0-9\-_]", "_", product["product_code"] or str(product_id))
    buf = _build_qr_png_bytes(token)
    return send_file(
        buf,
        mimetype="image/png",
        as_attachment=True,
        download_name=f"Inventra-QR-{safe_code}.png",
    )


@qr_bp.route("/products/<int:product_id>/qr/print")
@login_required
def print_product_qr(product_id):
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
        _ensure_product_qr(db, product)
    finally:
        db.close()

    return render_template(
        "qr_print.html",
        product=product,
        shop_name=session.get("shop_name", "Inventra – Unified Business Management"),
    )


@qr_bp.route("/qr-scanner")
@login_required
def qr_scanner():
    return render_template("qr_scanner.html")


@qr_bp.route("/qr/<path:raw_code>")
@login_required
def open_qr(raw_code):
    status, product, message = _resolve_qr(raw_code, session["shop_id"])
    if status == "ok":
        return redirect(url_for("products.product_detail", product_id=product["id"]))
    flash(message, "danger" if status in ("invalid", "unauthorized") else "warning")
    return redirect(url_for("qr.qr_scanner"))


@qr_bp.route("/api/qr/<path:raw_code>")
@login_required
def api_resolve_qr(raw_code):
    status, product, message = _resolve_qr(raw_code, session["shop_id"])
    if status == "ok":
        return jsonify({
            "status": "ok",
            "product_id": product["id"],
            "product_code": product["product_code"],
            "name": product["name"],
            "stock_quantity": product["stock_quantity"],
            "unit": product["unit"],
            "qr_code": product["qr_code"],
            "redirect_url": url_for("products.product_detail", product_id=product["id"]),
        })
    http_status = 400 if status == "invalid" else (403 if status == "unauthorized" else 404)
    return jsonify({"status": status, "message": message}), http_status


@qr_bp.route("/products/<int:product_id>/stock", methods=["POST"])
@login_required
def update_stock(product_id):
    """Perform stock-in, stock-out, or exact stock update and log movement history."""
    wants_json = request.is_json or "application/json" in (request.headers.get("Accept") or "")
    shop_id = session["shop_id"]
    user_id = session.get("user_id")
    role = session.get("role")

    def respond_error(msg: str, http_code: int = 400, cat: str = "danger"):
        if wants_json:
            return jsonify({"status": "error", "message": msg}), http_code
        flash(msg, cat)
        if http_code == 404:
            return redirect(url_for("products.list_products"))
        return redirect(url_for("products.product_detail", product_id=product_id))

    if role not in Config.USER_ROLES:
        return respond_error("Unauthorized role for stock updates.", 403)

    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload or {}
    action = str(payload.get("action", "")).strip().lower()
    note = str(payload.get("note", "")).strip()[:200] or None
    qty_raw = str(payload.get("quantity", "")).strip()

    if action not in VALID_STOCK_ACTIONS:
        return respond_error("Invalid stock action. Choose stock in, stock out, or set stock.", 400)

    try:
        qty = float(qty_raw)
    except ValueError:
        return respond_error("Quantity must be a valid number.", 400)

    if action in ("stock_in", "stock_out") and qty <= 0:
        return respond_error("Quantity must be greater than zero.", 400)
    if action == "set_stock" and qty < 0:
        return respond_error("Stock quantity cannot be negative.", 400)

    db = get_db()
    try:
        product = db.fetchone(
            "SELECT id, shop_id, name, stock_quantity, unit, is_active FROM products WHERE id = ? AND shop_id = ?",
            (product_id, shop_id),
        )
        if not product or not product["is_active"]:
            return respond_error("Product not found.", 404, "warning")

        prev_stock = round(float(product["stock_quantity"]), 3)
        qty_rounded = round(qty, 3)

        if action == "stock_in":
            new_stock = round(prev_stock + qty_rounded, 3)
            recorded_qty = qty_rounded
        elif action == "stock_out":
            if qty_rounded > prev_stock:
                return respond_error(
                    f"Insufficient stock. Available: {prev_stock} {product['unit']}.",
                    400,
                    "warning",
                )
            new_stock = round(prev_stock - qty_rounded, 3)
            recorded_qty = qty_rounded
        else:  # set_stock
            new_stock = qty_rounded
            recorded_qty = round(new_stock - prev_stock, 3)

        db.execute(
            "UPDATE products SET stock_quantity = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND shop_id = ?",
            (new_stock, product_id, shop_id),
        )
        db.execute(
            """
            INSERT INTO stock_movements (
                shop_id, product_id, user_id, action, quantity, previous_stock, new_stock, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shop_id, product_id, user_id, action, recorded_qty, prev_stock, new_stock, note),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        return respond_error(f"Could not update stock: {exc}", 500)
    finally:
        db.close()

    action_label = {"stock_in": "Stock In", "stock_out": "Stock Out", "set_stock": "Stock Set"}[action]
    msg = f"{action_label} recorded for '{product['name']}': {prev_stock} → {new_stock} {product['unit']}."
    if wants_json:
        return jsonify({
            "status": "ok",
            "message": msg,
            "product_id": product_id,
            "action": action,
            "quantity": recorded_qty,
            "previous_stock": prev_stock,
            "new_stock": new_stock,
        })
    flash(msg, "success")
    return redirect(url_for("products.product_detail", product_id=product_id))
