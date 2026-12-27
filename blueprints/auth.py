from functools import wraps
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
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from database import get_db, seed_default_categories

auth_bp = Blueprint("auth", __name__)

SHOP_NAME_RE = re.compile(r"^[A-Za-z0-9\s\-&'.]+$")
OWNER_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z\s\-']*$")
PHONE_10_RE = re.compile(r"^\d{10}$")
GMAIL_USER_CHARS_RE = re.compile(r"^[a-z0-9.]+$")


def _validate_gmail(email: str) -> str | None:
    """Validate that email is a valid @gmail.com address. Returns error message or None."""
    if not email:
        return "Enter a valid Gmail address."
    if " " in email or email.count("@") != 1:
        return "Enter a valid Gmail address."
    local, domain = email.split("@", 1)
    if domain != "gmail.com":
        return "Only Gmail addresses (@gmail.com) are accepted."
    if not (6 <= len(local) <= 30):
        return "Gmail username must contain 6–30 characters."
    if ".." in local:
        return "Gmail username cannot contain consecutive periods."
    if local.startswith(".") or local.endswith(".") or not GMAIL_USER_CHARS_RE.match(local):
        return "Enter a valid Gmail address."
    return None


def login_required(view_func):
    """Require an authenticated user with an active shop_id in session."""

    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session or "shop_id" not in session:
            flash("Please log in to access Inventra – Unified Business Management.", "warning")
            return redirect(url_for("auth.login"))
        return view_func(*args, **kwargs)

    return wrapped_view


def role_required(*allowed_roles):
    """Restrict route access to users with one of the allowed roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if "user_id" not in session or "shop_id" not in session:
                flash("Please log in to access Inventra – Unified Business Management.", "warning")
                return redirect(url_for("auth.login"))
            if session.get("role") not in allowed_roles:
                flash("You do not have permission to access that section.", "danger")
                return redirect(url_for("dashboard"))
            return view_func(*args, **kwargs)

        return wrapped_view

    return decorator


@auth_bp.route("/")
def welcome():
    """Public welcome homepage."""
    if "user_id" in session and "shop_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("welcome.html")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Multi-shop registration: creates a new shop and its admin user."""
    if "user_id" in session and "shop_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        shop_name = request.form.get("shop_name", "").strip()
        shop_type = request.form.get("shop_type", "General Retail").strip()
        owner_name = request.form.get("owner_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        form_data = {
            "shop_name": shop_name,
            "shop_type": shop_type,
            "owner_name": owner_name,
            "email": email,
            "phone": phone,
            "username": username,
        }
        errors = {}

        if not shop_name:
            errors["shop_name"] = "Shop name is required."
        elif not re.search(r"[A-Za-z]", shop_name) or not SHOP_NAME_RE.match(shop_name):
            errors["shop_name"] = "Please enter a valid shop name containing letters (numbers, spaces, hyphens, &, ', and . allowed)."

        if not owner_name:
            errors["owner_name"] = "Owner full name is required."
        elif not OWNER_NAME_RE.match(owner_name):
            errors["owner_name"] = "Please enter a valid owner name (letters, spaces, hyphens, and apostrophes only)."

        gmail_err = _validate_gmail(email)
        if gmail_err:
            errors["email"] = gmail_err

        if not phone or not PHONE_10_RE.match(phone):
            errors["phone"] = "Please enter a valid 10-digit phone number."

        if not username:
            errors["username"] = "Admin username is required."

        if not password or len(password) < 6:
            errors["password"] = "Password must be at least 6 characters."

        if errors:
            for msg in errors.values():
                flash(msg, "danger")
            return render_template(
                "register.html",
                categories=Config.RETAIL_CATEGORIES,
                errors=errors,
                form_data=form_data,
            ), 400

        db = get_db()
        try:
            existing_shop = db.fetchone("SELECT id FROM shops WHERE email = ?", (email,))
            existing_user = db.fetchone("SELECT id FROM users WHERE email = ?", (email,))
            if existing_shop or existing_user:
                flash("An account with this email already exists.", "danger")
                return render_template("register.html", categories=Config.RETAIL_CATEGORIES)

            shop_id = db.insert_returning_id(
                """
                INSERT INTO shops (shop_name, shop_type, owner_name, email, phone)
                VALUES (?, ?, ?, ?, ?)
                """,
                (shop_name, shop_type, owner_name, email, phone),
            )
            db.execute(
                """
                INSERT INTO users (shop_id, username, email, password_hash, full_name, role)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (shop_id, username, email, generate_password_hash(password), owner_name, "admin"),
            )
            seed_default_categories(db, shop_id)
            db.commit()
            flash(f"Shop '{shop_name}' registered! Please log in.", "success")
            return redirect(url_for("auth.login"))
        except Exception as exc:
            db.rollback()
            flash(f"Registration failed: {exc}", "danger")
        finally:
            db.close()

    return render_template("register.html", categories=Config.RETAIL_CATEGORIES)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Multi-tenant login using email or username + shop context."""
    if "user_id" in session and "shop_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip().lower()
        password = request.form.get("password", "")

        if not identifier or not password:
            flash("Email/username and password are required.", "danger")
            return render_template("login.html")

        db = get_db()
        try:
            user = db.fetchone(
                """
                SELECT u.*, s.shop_name, s.shop_type
                FROM users u
                JOIN shops s ON u.shop_id = s.id
                WHERE (u.email = ? OR u.username = ?) AND u.is_active = ? AND s.is_active = ?
                """,
                (identifier, identifier, True, True),
            )
        finally:
            db.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["shop_id"] = user["shop_id"]
            session["shop_name"] = user["shop_name"]
            session["shop_type"] = user["shop_type"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            flash(f"Welcome back, {user['full_name']} ({user['shop_name']})!", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid credentials or inactive account.", "danger")

    return render_template("login.html")


@auth_bp.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.welcome"))
