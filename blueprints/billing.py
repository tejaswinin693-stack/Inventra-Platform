from datetime import datetime
import secrets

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
from database import get_db

billing_bp = Blueprint("billing", __name__)

PAYMENT_METHODS = ["Cash", "UPI", "Card", "Other"]


def _generate_invoice_number(db, shop_id: int) -> str:
    """Generate a unique per-shop invoice number."""
    date_part = datetime.now().strftime("%Y%m%d")
    for _ in range(10):
        suffix = secrets.token_hex(3).upper()
        candidate = f"INV-{date_part}-{shop_id}-{suffix}"
        exists = db.fetchone(
            "SELECT id FROM sales WHERE shop_id = ? AND bill_number = ?",
            (shop_id, candidate),
        )
        if not exists:
            return candidate
    raise RuntimeError("Could not generate a unique invoice number.")


@billing_bp.route("/billing")
@login_required
def pos_page():
    return render_template("billing.html", payment_methods=PAYMENT_METHODS)


@billing_bp.route("/api/billing/search")
@login_required
def search_products():
    """Search active products in the logged-in shop by name, product_code, barcode, or qr_code."""
    shop_id = session["shop_id"]
    query = (request.args.get("q") or "").strip()
    db = get_db()
    try:
        if query:
            like = f"%{query}%"
            rows = db.fetchall(
                """
                SELECT id, product_code, barcode, qr_code, name, price, stock_quantity, unit
                FROM products
                WHERE shop_id = ? AND is_active = ?
                  AND (
                      LOWER(name) LIKE LOWER(?)
                      OR LOWER(product_code) LIKE LOWER(?)
                      OR LOWER(COALESCE(barcode, '')) LIKE LOWER(?)
                      OR LOWER(COALESCE(qr_code, '')) LIKE LOWER(?)
                  )
                ORDER BY name ASC
                LIMIT 20
                """,
                (shop_id, True, like, like, like, like),
            )
        else:
            rows = db.fetchall(
                """
                SELECT id, product_code, barcode, qr_code, name, price, stock_quantity, unit
                FROM products
                WHERE shop_id = ? AND is_active = ?
                ORDER BY name ASC
                LIMIT 20
                """,
                (shop_id, True),
            )
    finally:
        db.close()

    return jsonify({"status": "ok", "products": rows})


@billing_bp.route("/api/billing/checkout", methods=["POST"])
@login_required
def checkout():
    """Atomically validate stock, record sale + invoice items, and deduct product stock."""
    shop_id = session["shop_id"]
    user_id = session.get("user_id")
    payload = request.get_json(silent=True) or {}

    items_raw = payload.get("items")
    if not isinstance(items_raw, list) or len(items_raw) == 0:
        return jsonify({"status": "error", "message": "Cart is empty. Add at least one product."}), 400

    customer_name = (payload.get("customer_name") or "").strip() or "Walk-in Customer"
    customer_name = customer_name[:120]
    payment_method = (payload.get("payment_method") or "Cash").strip()
    if payment_method not in PAYMENT_METHODS:
        payment_method = "Cash"

    try:
        discount_amount = round(float(payload.get("discount_amount", 0) or 0), 2)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Discount must be a valid number."}), 400
    if discount_amount < 0:
        return jsonify({"status": "error", "message": "Discount cannot be negative."}), 400

    # Merge duplicate product_ids so total requested quantity is checked atomically
    merged_qty: dict[int, float] = {}
    for entry in items_raw:
        if not isinstance(entry, dict):
            return jsonify({"status": "error", "message": "Invalid cart item format."}), 400
        try:
            pid = int(entry.get("product_id"))
            qty = round(float(entry.get("quantity")), 3)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Each cart item must have a valid product and quantity."}), 400
        if qty <= 0:
            return jsonify({"status": "error", "message": "Quantity must be greater than zero."}), 400
        merged_qty[pid] = round(merged_qty.get(pid, 0.0) + qty, 3)

    db = get_db()
    try:
        line_items = []
        subtotal = 0.0

        # Validate every product exists in this shop and has sufficient stock
        for pid, req_qty in merged_qty.items():
            product = db.fetchone(
                """
                SELECT id, shop_id, product_code, name, price, stock_quantity, unit, is_active
                FROM products
                WHERE id = ? AND shop_id = ? AND is_active = ?
                """,
                (pid, shop_id, True),
            )
            if not product:
                db.rollback()
                return jsonify({"status": "error", "message": "One or more products were not found in your shop."}), 404

            available = round(float(product["stock_quantity"]), 3)
            if req_qty > available:
                db.rollback()
                return jsonify({
                    "status": "error",
                    "message": f"Insufficient stock for '{product['name']}'. Requested: {req_qty} {product['unit']}, Available: {available} {product['unit']}.",
                }), 400

            unit_price = round(float(product["price"]), 2)
            line_sub = round(unit_price * req_qty, 2)
            subtotal = round(subtotal + line_sub, 2)
            line_items.append({
                "product_id": product["id"],
                "product_code": product["product_code"],
                "product_name": product["name"],
                "quantity": req_qty,
                "unit": product["unit"],
                "unit_price": unit_price,
                "subtotal": line_sub,
                "prev_stock": available,
                "new_stock": round(available - req_qty, 3),
            })

        if discount_amount > subtotal:
            db.rollback()
            return jsonify({
                "status": "error",
                "message": f"Discount (₹{discount_amount:.2f}) cannot exceed subtotal (₹{subtotal:.2f}).",
            }), 400

        grand_total = round(subtotal - discount_amount, 2)
        bill_number = _generate_invoice_number(db, shop_id)

        sale_id = db.insert_returning_id(
            """
            INSERT INTO sales (
                shop_id, user_id, bill_number, customer_name, subtotal, discount_amount, total_amount, payment_method
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shop_id, user_id, bill_number, customer_name, subtotal, discount_amount, grand_total, payment_method),
        )

        for item in line_items:
            db.execute(
                """
                INSERT INTO sale_items (
                    shop_id, sale_id, product_id, product_code, product_name, quantity, unit, unit_price, subtotal
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    shop_id,
                    sale_id,
                    item["product_id"],
                    item["product_code"],
                    item["product_name"],
                    item["quantity"],
                    item["unit"],
                    item["unit_price"],
                    item["subtotal"],
                ),
            )
            db.execute(
                """
                UPDATE products
                SET stock_quantity = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND shop_id = ? AND stock_quantity >= ?
                """,
                (item["new_stock"], item["product_id"], shop_id, item["quantity"]),
            )
            db.execute(
                """
                INSERT INTO stock_movements (
                    shop_id, product_id, user_id, action, quantity, previous_stock, new_stock, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    shop_id,
                    item["product_id"],
                    user_id,
                    "stock_out",
                    item["quantity"],
                    item["prev_stock"],
                    item["new_stock"],
                    f"Sale {bill_number}",
                ),
            )

        db.commit()
    except Exception as exc:
        db.rollback()
        return jsonify({"status": "error", "message": f"Sale failed and was rolled back: {exc}"}), 500
    finally:
        db.close()

    return jsonify({
        "status": "ok",
        "sale_id": sale_id,
        "bill_number": bill_number,
        "subtotal": subtotal,
        "discount_amount": discount_amount,
        "total_amount": grand_total,
        "invoice_url": url_for("billing.view_invoice", sale_id=sale_id),
    }), 201


@billing_bp.route("/sales")
@login_required
def sales_history():
    shop_id = session["shop_id"]
    search = (request.args.get("q") or "").strip()
    db = get_db()
    try:
        if search:
            like = f"%{search}%"
            sales = db.fetchall(
                """
                SELECT s.*, u.full_name AS cashier_name,
                       (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id = s.id AND si.shop_id = s.shop_id) AS item_count
                FROM sales s
                LEFT JOIN users u ON s.user_id = u.id AND u.shop_id = s.shop_id
                WHERE s.shop_id = ?
                  AND (LOWER(s.bill_number) LIKE LOWER(?) OR LOWER(s.customer_name) LIKE LOWER(?))
                ORDER BY s.id DESC
                LIMIT 100
                """,
                (shop_id, like, like),
            )
        else:
            sales = db.fetchall(
                """
                SELECT s.*, u.full_name AS cashier_name,
                       (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id = s.id AND si.shop_id = s.shop_id) AS item_count
                FROM sales s
                LEFT JOIN users u ON s.user_id = u.id AND u.shop_id = s.shop_id
                WHERE s.shop_id = ?
                ORDER BY s.id DESC
                LIMIT 100
                """,
                (shop_id,),
            )
    finally:
        db.close()

    return render_template("sales_history.html", sales=sales, search=search)


@billing_bp.route("/sales/<int:sale_id>")
@login_required
def view_invoice(sale_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        sale = db.fetchone(
            """
            SELECT s.*, u.full_name AS cashier_name,
                   sh.shop_name, sh.phone AS shop_phone, sh.address AS shop_address,
                   sh.gst_number AS shop_gst, sh.logo_path AS shop_logo
            FROM sales s
            JOIN shops sh ON s.shop_id = sh.id
            LEFT JOIN users u ON s.user_id = u.id AND u.shop_id = s.shop_id
            WHERE s.id = ? AND s.shop_id = ?
            """,
            (sale_id, shop_id),
        )
        items = []
        if sale:
            items = db.fetchall(
                "SELECT * FROM sale_items WHERE sale_id = ? AND shop_id = ? ORDER BY id ASC",
                (sale_id, shop_id),
            )
    finally:
        db.close()

    if not sale:
        flash("Invoice not found.", "warning")
        return redirect(url_for("billing.sales_history"))

    return render_template("invoice.html", sale=sale, items=items)
