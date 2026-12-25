from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from blueprints.auth import login_required
from database import get_db

suppliers_bp = Blueprint("suppliers", __name__)


@suppliers_bp.route("/suppliers")
@login_required
def list_suppliers():
    shop_id = session["shop_id"]
    search = request.args.get("q", "").strip()
    db = get_db()
    try:
        if search:
            like = f"%{search}%"
            suppliers = db.fetchall(
                """
                SELECT * FROM suppliers
                WHERE shop_id = ? AND (name LIKE ? OR COALESCE(contact_person, '') LIKE ? OR COALESCE(phone, '') LIKE ?)
                ORDER BY name ASC
                """,
                (shop_id, like, like, like),
            )
        else:
            suppliers = db.fetchall(
                "SELECT * FROM suppliers WHERE shop_id = ? ORDER BY name ASC",
                (shop_id,),
            )
    finally:
        db.close()

    return render_template("suppliers.html", suppliers=suppliers, search=search)


@suppliers_bp.route("/suppliers/add", methods=["GET", "POST"])
@login_required
def add_supplier():
    shop_id = session["shop_id"]
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        contact_person = request.form.get("contact_person", "").strip() or None
        phone = request.form.get("phone", "").strip() or None
        email = request.form.get("email", "").strip() or None
        address = request.form.get("address", "").strip() or None
        notes = request.form.get("notes", "").strip() or None

        if not name:
            flash("Supplier name is required.", "danger")
            return render_template("supplier_form.html", supplier=None)

        db = get_db()
        try:
            db.execute(
                """
                INSERT INTO suppliers (shop_id, name, contact_person, phone, email, address, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (shop_id, name, contact_person, phone, email, address, notes),
            )
            db.commit()
            flash(f"Supplier '{name}' added.", "success")
            return redirect(url_for("suppliers.list_suppliers"))
        except Exception as exc:
            db.rollback()
            flash(f"Could not add supplier: {exc}", "danger")
        finally:
            db.close()

    return render_template("supplier_form.html", supplier=None)


@suppliers_bp.route("/suppliers/<int:supplier_id>")
@login_required
def supplier_detail(supplier_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        supplier = db.fetchone(
            "SELECT * FROM suppliers WHERE id = ? AND shop_id = ?",
            (supplier_id, shop_id),
        )
        if not supplier:
            flash("Supplier not found.", "warning")
            return redirect(url_for("suppliers.list_suppliers"))
        products = db.fetchall(
            "SELECT * FROM products WHERE supplier_id = ? AND shop_id = ? AND is_active = ? ORDER BY name",
            (supplier_id, shop_id, True),
        )
    finally:
        db.close()

    return render_template("supplier_detail.html", supplier=supplier, products=products)


@suppliers_bp.route("/suppliers/<int:supplier_id>/edit", methods=["GET", "POST"])
@login_required
def edit_supplier(supplier_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        supplier = db.fetchone(
            "SELECT * FROM suppliers WHERE id = ? AND shop_id = ?",
            (supplier_id, shop_id),
        )
        if not supplier:
            flash("Supplier not found.", "warning")
            return redirect(url_for("suppliers.list_suppliers"))

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            contact_person = request.form.get("contact_person", "").strip() or None
            phone = request.form.get("phone", "").strip() or None
            email = request.form.get("email", "").strip() or None
            address = request.form.get("address", "").strip() or None
            notes = request.form.get("notes", "").strip() or None

            if not name:
                flash("Supplier name is required.", "danger")
                return render_template("supplier_form.html", supplier=supplier)

            db.execute(
                """
                UPDATE suppliers
                SET name = ?, contact_person = ?, phone = ?, email = ?, address = ?, notes = ?
                WHERE id = ? AND shop_id = ?
                """,
                (name, contact_person, phone, email, address, notes, supplier_id, shop_id),
            )
            db.commit()
            flash(f"Supplier '{name}' updated.", "success")
            return redirect(url_for("suppliers.supplier_detail", supplier_id=supplier_id))
    finally:
        db.close()

    return render_template("supplier_form.html", supplier=supplier)


@suppliers_bp.route("/suppliers/<int:supplier_id>/delete", methods=["POST"])
@login_required
def delete_supplier(supplier_id):
    shop_id = session["shop_id"]
    db = get_db()
    try:
        db.execute("DELETE FROM suppliers WHERE id = ? AND shop_id = ?", (supplier_id, shop_id))
        db.commit()
        flash("Supplier deleted.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not delete supplier: {exc}", "danger")
    finally:
        db.close()

    return redirect(url_for("suppliers.list_suppliers"))
