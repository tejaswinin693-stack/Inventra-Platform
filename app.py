from datetime import date, timedelta
import os
from flask import Flask, render_template, session
from werkzeug.middleware.proxy_fix import ProxyFix

from blueprints.auth import auth_bp, login_required
from blueprints.billing import billing_bp
from blueprints.products import products_bp
from blueprints.qr import qr_bp
from blueprints.settings import settings_bp
from blueprints.suppliers import suppliers_bp
from config import Config
from database import get_db, init_db


def create_app() -> Flask:
    """Application factory for StockSphere."""
    app = Flask(__name__)
    app.config.from_object(Config)
    app.secret_key = Config.SECRET_KEY

    # Respect X-Forwarded-* headers when running behind an HTTPS tunnel or reverse proxy
    if os.environ.get("TRUST_PROXY", "1").lower() in ("1", "true", "yes"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Initialize multi-tenant database tables
    init_db()

    # Register Blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(qr_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(suppliers_bp)

    @app.route("/dashboard")
    @login_required
    def dashboard():
        shop_id = session["shop_id"]
        today_str = date.today().isoformat()
        soon_7_str = (date.today() + timedelta(days=7)).isoformat()
        soon_30_str = (date.today() + timedelta(days=30)).isoformat()

        db = get_db()
        try:
            shop = db.fetchone(
                "SELECT shop_name, shop_type, owner_name, email, phone, address, gst_number, logo_path FROM shops WHERE id = ?",
                (shop_id,),
            ) or {}
            total_products = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM products WHERE shop_id = ? AND is_active = ?",
                (shop_id, True),
            )["cnt"]
            total_stock = db.fetchone(
                "SELECT COALESCE(SUM(stock_quantity), 0) AS total FROM products WHERE shop_id = ? AND is_active = ?",
                (shop_id, True),
            )["total"]
            low_stock_count = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM products WHERE shop_id = ? AND is_active = ? AND stock_quantity > 0 AND stock_quantity <= low_stock_threshold",
                (shop_id, True),
            )["cnt"]
            out_of_stock_count = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM products WHERE shop_id = ? AND is_active = ? AND stock_quantity <= 0",
                (shop_id, True),
            )["cnt"]
            expired_count = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM products WHERE shop_id = ? AND is_active = ? AND expiry_date IS NOT NULL AND expiry_date != '' AND expiry_date < ?",
                (shop_id, True, today_str),
            )["cnt"]
            expiring_soon_count = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM products WHERE shop_id = ? AND is_active = ? AND expiry_date IS NOT NULL AND expiry_date != '' AND expiry_date >= ? AND expiry_date <= ?",
                (shop_id, True, today_str, soon_7_str),
            )["cnt"]
            total_suppliers = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM suppliers WHERE shop_id = ?",
                (shop_id,),
            )["cnt"]

            low_stock_items = db.fetchall(
                """
                SELECT id, name, product_code, stock_quantity, unit, low_stock_threshold
                FROM products
                WHERE shop_id = ? AND is_active = ? AND stock_quantity <= low_stock_threshold
                ORDER BY stock_quantity ASC LIMIT 5
                """,
                (shop_id, True),
            )
            expiring_items = db.fetchall(
                """
                SELECT id, name, product_code, expiry_date, stock_quantity, unit
                FROM products
                WHERE shop_id = ? AND is_active = ? AND expiry_date IS NOT NULL AND expiry_date != '' AND expiry_date <= ?
                ORDER BY expiry_date ASC LIMIT 5
                """,
                (shop_id, True, soon_30_str),
            )
            in_stock_count = max(0, total_products - low_stock_count - out_of_stock_count)
            sales_summary = db.fetchone(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(total_amount), 0) AS total FROM sales WHERE shop_id = ?",
                (shop_id,),
            ) or {"cnt": 0, "total": 0}
            category_breakdown = db.fetchall(
                """
                SELECT category, COUNT(*) AS cnt
                FROM products
                WHERE shop_id = ? AND is_active = ?
                GROUP BY category
                ORDER BY cnt DESC
                LIMIT 6
                """,
                (shop_id, True),
            )
            recent_sales = db.fetchall(
                """
                SELECT id, bill_number, customer_name, total_amount, payment_method, created_at
                FROM sales
                WHERE shop_id = ?
                ORDER BY id DESC
                LIMIT 5
                """,
                (shop_id,),
            )
        finally:
            db.close()

        return render_template(
            "dashboard.html",
            shop=shop,
            shop_name=shop.get("shop_name") or session.get("shop_name"),
            shop_type=shop.get("shop_type") or session.get("shop_type"),
            role=session.get("role"),
            full_name=session.get("full_name"),
            total_products=total_products,
            total_stock=round(total_stock, 2),
            in_stock_count=in_stock_count,
            low_stock_count=low_stock_count,
            out_of_stock_count=out_of_stock_count,
            expired_count=expired_count,
            expiring_soon_count=expiring_soon_count,
            total_suppliers=total_suppliers,
            total_sales_count=sales_summary["cnt"],
            total_sales_revenue=round(float(sales_summary["total"] or 0), 2),
            category_breakdown=category_breakdown,
            recent_sales=recent_sales,
            low_stock_items=low_stock_items,
            expiring_items=expiring_items,
            today_str=today_str,
        )

    return app


if __name__ == "__main__":
    application = create_app()
    port = int(os.environ.get("PORT", 5000))
    debug_mode = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    use_adhoc_ssl = os.environ.get("SSL_ADHOC", "").lower() in ("1", "true", "yes")
    run_kwargs = {"host": "0.0.0.0", "port": port, "debug": debug_mode}
    if use_adhoc_ssl:
        run_kwargs["ssl_context"] = "adhoc"
    application.run(**run_kwargs)
