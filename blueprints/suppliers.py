import re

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

SUPPLIER_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z\s\-&]*$")
CONTACT_PERSON_RE = re.compile(r"^[A-Za-z][A-Za-z\s\-']*$")
PHONE_RE = re.compile(r"^\d{10}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _validate_supplier_form(form):
    """Validate supplier form fields and return (cleaned_data, field_errors)."""
    name = form.get("name", "").strip()
    contact_person = form.get("contact_person", "").strip()
    phone = form.get("phone", "").strip()
    email = form.get("email", "").strip()
    address = form.get("address", "").strip() or None
    notes = form.get("notes", "").strip() or None

    errors = {}

    if not name:
        errors["name"] = "Supplier name is required."
    elif not SUPPLIER_NAME_RE.match(name):
        errors["name"] = "Please enter a valid supplier name (letters, spaces, hyphens, and & only)."

    if not contact_person:
        errors["contact_person"] = "Contact person name is required."
    elif not CONTACT_PERSON_RE.match(contact_person):
        errors["contact_person"] = "Please enter a valid contact person name (letters, spaces, hyphens, and apostrophes only)."

    if not phone or not PHONE_RE.match(phone):
        errors["phone"] = "Please enter a valid 10-digit phone number."

    if not email or not EMAIL_RE.match(email):
        errors["email"] = "Please enter a valid email address."

    cleaned = {
        "name": name,
        "contact_person": contact_person,
        "phone": phone,
        "email": email,
        "address": address,
        "notes": notes,
    }
    return cleaned, errors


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
        data, errors = _validate_supplier_form(request.form)
        if errors:
            for msg in errors.values():
                flash(msg, "danger")
            return render_template(
                "supplier_form.html",
                supplier=None,
                errors=errors,
                form_data=data,
            ), 400

        db = get_db()
        try:
            db.execute(
                """
                INSERT INTO suppliers (shop_id, name, contact_person, phone, email, address, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    shop_id,
                    data["name"],
                    data["contact_person"],
                    data["phone"],
                    data["email"],
                    data["address"],
                    data["notes"],
                ),
            )
            db.commit()
            flash(f"Supplier '{data['name']}' added.", "success")
            return redirect(url_for("suppliers.list_suppliers"))
        except Exception as exc:
            db.rollback()
            flash(f"Could not add supplier: {exc}", "danger")
        finally:
            db.close()

    return render_template("supplier_form.html", supplier=None, errors={}, form_data={})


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
            data, errors = _validate_supplier_form(request.form)
            if errors:
                for msg in errors.values():
                    flash(msg, "danger")
                return render_template(
                    "supplier_form.html",
                    supplier=supplier,
                    errors=errors,
                    form_data=data,
                ), 400

            db.execute(
                """
                UPDATE suppliers
                SET name = ?, contact_person = ?, phone = ?, email = ?, address = ?, notes = ?
                WHERE id = ? AND shop_id = ?
                """,
                (
                    data["name"],
                    data["contact_person"],
                    data["phone"],
                    data["email"],
                    data["address"],
                    data["notes"],
                    supplier_id,
                    shop_id,
                ),
            )
            db.commit()
            flash(f"Supplier '{data['name']}' updated.", "success")
            return redirect(url_for("suppliers.supplier_detail", supplier_id=supplier_id))
    finally:
        db.close()

    return render_template("supplier_form.html", supplier=supplier, errors={}, form_data={})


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
