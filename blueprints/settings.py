import os
from pathlib import Path
import re
import secrets

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash

from blueprints.auth import role_required
from config import Config
from database import get_db

settings_bp = Blueprint("settings", __name__)

ALLOWED_LOGO_EXTS = {"png", "jpg", "jpeg", "webp"}
MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+\-\s()]{6,20}$")
GST_RE = re.compile(r"^[A-Z0-9]{15}$")


def _logo_upload_dir() -> Path:
    path = Path(current_app.root_path) / "static" / "uploads" / "logos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_remove_logo(logo_path: str | None):
    if not logo_path or not logo_path.startswith("uploads/logos/"):
        return
    try:
        full_path = (Path(current_app.root_path) / "static" / logo_path).resolve()
        upload_root = _logo_upload_dir().resolve()
        if str(full_path).startswith(str(upload_root)) and full_path.is_file():
            full_path.unlink()
    except OSError:
        pass


@settings_bp.route("/settings", methods=["GET", "POST"])
@role_required("admin")
def shop_settings():
    shop_id = session["shop_id"]
    db = get_db()
    try:
        if request.method == "POST":
            shop_name = request.form.get("shop_name", "").strip()
            shop_type = request.form.get("shop_type", "General Retail").strip() or "General Retail"
            owner_name = request.form.get("owner_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip() or None
            address = request.form.get("address", "").strip() or None
            gst_number = request.form.get("gst_number", "").strip().upper() or None

            errors = []
            if not shop_name or len(shop_name) > 120:
                errors.append("Shop name is required (max 120 characters).")
            if not owner_name or len(owner_name) > 120:
                errors.append("Owner name is required (max 120 characters).")
            if not email or not EMAIL_RE.match(email):
                errors.append("Please enter a valid email address.")
            if phone and not PHONE_RE.match(phone):
                errors.append("Please enter a valid phone number (6–20 digits).")
            if gst_number and not GST_RE.match(gst_number):
                errors.append("GST number must be exactly 15 alphanumeric characters (or leave blank).")
            if shop_type not in Config.RETAIL_CATEGORIES and len(shop_type) > 80:
                errors.append("Invalid business type.")

            if not errors:
                clash = db.fetchone(
                    "SELECT id FROM shops WHERE email = ? AND id != ?",
                    (email, shop_id),
                )
                if clash:
                    errors.append("Another shop is already registered with that email address.")

            if errors:
                for msg in errors:
                    flash(msg, "danger")
            else:
                db.execute(
                    """
                    UPDATE shops
                    SET shop_name = ?, shop_type = ?, owner_name = ?, email = ?,
                        phone = ?, address = ?, gst_number = ?
                    WHERE id = ?
                    """,
                    (shop_name, shop_type, owner_name, email, phone, address, gst_number, shop_id),
                )
                db.commit()
                session["shop_name"] = shop_name
                session["shop_type"] = shop_type
                flash("Shop profile updated successfully.", "success")
                return redirect(url_for("settings.shop_settings"))

        shop = db.fetchone(
            """
            SELECT id, shop_name, shop_type, owner_name, email, phone, address, gst_number, logo_path
            FROM shops
            WHERE id = ?
            """,
            (shop_id,),
        )
    finally:
        db.close()

    if not shop:
        flash("Shop profile not found.", "danger")
        return redirect(url_for("dashboard"))

    return render_template(
        "settings.html",
        shop=shop,
        categories=Config.RETAIL_CATEGORIES,
    )


@settings_bp.route("/settings/logo", methods=["POST"])
@role_required("admin")
def upload_logo():
    shop_id = session["shop_id"]
    file = request.files.get("logo")
    if not file or not file.filename:
        flash("Please select an image file to upload.", "warning")
        return redirect(url_for("settings.shop_settings"))

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_LOGO_EXTS:
        flash("Unsupported file format. Please upload PNG, JPG, JPEG, or WEBP.", "danger")
        return redirect(url_for("settings.shop_settings"))

    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size == 0 or size > MAX_LOGO_BYTES:
        flash("Logo file must be between 1 byte and 2 MB.", "danger")
        return redirect(url_for("settings.shop_settings"))

    try:
        img = Image.open(file.stream)
        img.verify()
    except (UnidentifiedImageError, OSError, Exception):
        flash("Uploaded file is not a valid image.", "danger")
        return redirect(url_for("settings.shop_settings"))

    file.stream.seek(0)
    filename = f"shop_{shop_id}_{secrets.token_hex(4)}.{ext}"
    upload_dir = _logo_upload_dir()
    dest = upload_dir / filename
    rel_path = f"uploads/logos/{filename}"

    db = get_db()
    try:
        current = db.fetchone("SELECT logo_path FROM shops WHERE id = ?", (shop_id,))
        old_logo = current.get("logo_path") if current else None
        file.save(str(dest))
        db.execute("UPDATE shops SET logo_path = ? WHERE id = ?", (rel_path, shop_id))
        db.commit()
        if old_logo and old_logo != rel_path:
            _safe_remove_logo(old_logo)
        flash("Shop logo updated successfully.", "success")
    except Exception as exc:
        db.rollback()
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        flash(f"Could not save logo: {exc}", "danger")
    finally:
        db.close()

    return redirect(url_for("settings.shop_settings"))


@settings_bp.route("/settings/password", methods=["POST"])
@role_required("admin")
def change_password():
    shop_id = session["shop_id"]
    user_id = session["user_id"]
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not current_password or not new_password or not confirm_password:
        flash("All password fields are required.", "danger")
        return redirect(url_for("settings.shop_settings"))
    if len(new_password) < 6:
        flash("New password must be at least 6 characters.", "danger")
        return redirect(url_for("settings.shop_settings"))
    if new_password != confirm_password:
        flash("New password and confirmation do not match.", "danger")
        return redirect(url_for("settings.shop_settings"))

    db = get_db()
    try:
        user = db.fetchone(
            "SELECT id, password_hash FROM users WHERE id = ? AND shop_id = ?",
            (user_id, shop_id),
        )
        if not user or not check_password_hash(user["password_hash"], current_password):
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("settings.shop_settings"))

        new_hash = generate_password_hash(new_password)
        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ? AND shop_id = ?",
            (new_hash, user_id, shop_id),
        )
        db.commit()
        flash("Password changed successfully.", "success")
    except Exception as exc:
        db.rollback()
        flash(f"Could not change password: {exc}", "danger")
    finally:
        db.close()

    return redirect(url_for("settings.shop_settings"))
