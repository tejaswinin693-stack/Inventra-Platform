# StockSphere — Smart Inventory & Shop Management Platform

StockSphere is a multi-tenant Flask web application for retail inventory management across Grocery, Stationery, and General Retail shops. Every shop operates in strict isolation using `shop_id` scoping across all tables, routes, and APIs.

---

## Features

- **Multi-Shop Authentication & Roles**: Shop registration, login/logout, password hashing via Werkzeug, role-based access (`admin`, `manager`, `cashier`), and strict `shop_id` tenant isolation.
- **Dashboard**: Clickable KPI cards (total products, total stock, low/out-of-stock, expired, expiring in 7 days, suppliers), alerts tables, and live shop branding (logo, phone, address, GST).
- **Products & Categories**: Full CRUD, search (name/code/barcode), category/status filters, sorting, pagination, decimal stock quantities, measurement units, expiry/MFG/batch/MRP tracking, and seeded + custom per-shop categories.
- **Suppliers**: Full CRUD, search, and product-supplier association.
- **Manufacturer Barcode Scanning & Lookup**:
  - Android rear-camera scanning via locally vendored `@zxing/browser@0.1.5` (`static/js/zxing-browser.min.js`) supporting EAN-13, EAN-8, UPC-A, UPC-E, Code 128, Code 39, ITF, and QR codes.
  - USB HID keyboard-wedge scanner support and manual entry fallback.
  - Server-side `/api/products/lookup` with Open Food Facts → Open Products Facts → Open Beauty Facts → UPCitemdb fallback, bounded TTL caching, and shop-scoped duplicate detection.
  - Package Label OCR (`static/js/tesseract.min.js` + `/api/products/parse-ocr`) for extracting MFG, EXP, Batch No, MRP, and Net Weight (always reviewable before saving).
- **Internal QR Code System (Phase 4)**:
  - Unique `SSQR-<shop_id>-<12-HEX>` identifier per product (auto-generated and backfilled).
  - PNG image endpoint, download, print-ready label view, and mobile/desktop `/qr-scanner`.
  - Quick Stock In / Stock Out / Set Stock updates with `stock_movements` audit history.
  - Safe rejection of invalid (`400`), missing/deleted (`404`), and cross-shop (`403`) QR codes.
- **Billing / POS & Invoices**:
  - Responsive POS page (`/billing`) with product search (name/code/barcode/QR), multi-item cart, quantity editing, auto-calculated subtotal/discount/grand total.
  - Transactional checkout (`/api/billing/checkout`) with atomic stock deduction, insufficient-stock rollback protection, unique `INV-YYYYMMDD-<shop_id>-<6-HEX>` invoice numbers, and `stock_movements` logging.
  - Printable customer invoices (`/sales/<id>`) with shop logo, name, address, phone, GST, items, and totals.
  - Sales History (`/sales`) with invoice/customer search.
- **Shop Profile & Settings (Phase 5)**:
  - Admin-only (`/settings`) profile editor (shop name, business type, owner, email, phone, address, optional 15-char GST).
  - Validated PNG/JPG/WEBP logo upload (≤ 2 MB, verified via Pillow).
  - Secure password change (current password verification + hashed update).

---

## Local Installation

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux/macOS
source .venv/bin/activate

pip install -r requirements.txt
```

Create a `.env` file (copied from `.env.example`) for local or production settings:

```env
FLASK_ENV=production
FLASK_DEBUG=0
SECRET_KEY=<generate-a-strong-random-secret>
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/stocksphere
PORT=5000
TRUST_PROXY=1
SESSION_COOKIE_SECURE=1
PREFERRED_URL_SCHEME=https
```

Run locally (SQLite fallback `stocksphere_local.db` is used automatically if `DATABASE_URL` is blank):

```powershell
# Standard local dev
$env:FLASK_DEBUG="1"; python app.py

# Production-style local run (debug OFF)
python app.py
```

---

## Database Architecture

Unified `DBWrapper` in `database.py` supports **PostgreSQL** (primary for production via `DATABASE_URL`) and **SQLite** (local fallback). `init_db()` creates tables and runs idempotent migrations on startup.

| Table | Purpose |
| --- | --- |
| `shops` | Tenant shop profiles (`gst_number`, `logo_path`, contact info) |
| `users` | Per-shop users with hashed passwords and role (`admin`, `manager`, `cashier`) |
| `categories` | Seeded & custom per-shop product categories |
| `suppliers` | Per-shop supplier directory |
| `products` | Inventory items, barcodes, unique `qr_code`, expiry/MFG/batch/MRP, decimal stock |
| `stock_movements` | Audit log for Stock In / Stock Out / Set Stock / Sale deductions |
| `sales` | Completed POS invoices (`bill_number`, `subtotal`, `discount_amount`, `total_amount`) |
| `sale_items` | Line items per invoice |

**Indexes**: `idx_products_shop`, `idx_products_barcode`, `idx_products_qr_code` (unique), `idx_categories_shop`, `idx_suppliers_shop`, `idx_stock_movements_product`, `idx_sales_shop_created`, `idx_sale_items_sale`.

### Backup & Restore

- **SQLite**: Back up `stocksphere_local.db` using Python's `sqlite3.Connection.backup()` API (or copy while stopped) into `backups/`. Restore by replacing the file while the app is stopped and checking `PRAGMA integrity_check;`.
- **PostgreSQL**:
  ```bash
  pg_dump "$DATABASE_URL" > stocksphere_backup.sql
  psql "$DATABASE_URL" < stocksphere_backup.sql
  ```

---

## Deployment Instructions (Render / Railway / Gunicorn)

1. Provision a PostgreSQL database and copy its connection string into `DATABASE_URL`.
2. Set environment variables on your hosting platform:
   - `SECRET_KEY` — strong random value (never commit it)
   - `DATABASE_URL` — PostgreSQL connection string
   - `FLASK_ENV=production`
   - `FLASK_DEBUG=0`
   - `TRUST_PROXY=1`
   - `SESSION_COOKIE_SECURE=1`
   - `PREFERRED_URL_SCHEME=https`
3. Start command (configured in `Procfile`):
   ```text
   web: gunicorn "app:create_app()"
   ```
4. **HTTPS for Camera Scanning**: Mobile browsers require HTTPS (`https://...`) for `getUserMedia` camera access. Production hosts provide HTTPS automatically. For local Android phone testing, run `python app.py` and expose via a tunnel such as `ssh -R 80:127.0.0.1:5000 nokey@localhost.run` or `cloudflared tunnel --url http://127.0.0.1:5000`.

---

## Automated Testing Summary

Verified with `python -m py_compile` and isolated SQLite end-to-end suites:
- Registration, login, and role-based access (`admin` vs `cashier`).
- Strict `shop_id` tenant isolation across products, categories, suppliers, QR codes, billing, invoices, and settings.
- Manufacturer barcode lookup fallbacks (Open Food Facts → Open Products Facts → Open Beauty Facts → UPCitemdb), TTL caching, and `not_found` vs `unavailable` handling.
- Internal QR generation, backfill, download, print label, scan decoding (verified in headless Edge), stock updates, and movement history.
- Multi-product Billing/POS checkout, decimal quantities, insufficient-stock & discount rollback, invoice printing, and Sales History search.
- Shop profile editing, GST/email validation, PNG/JPG/WEBP logo upload verification, and password change.
- SQLite `PRAGMA integrity_check` (`ok`) and non-destructive backup/restore verification.

---

## Known Limitations

- **Physical Camera Verification**: Live rear-camera scanning on a physical Android phone over HTTPS cannot be executed in headless automated tests and should be verified manually before live shop rollout.
- **OCR Runtime Assets**: `static/js/tesseract.min.js` is vendored locally, but its Tesseract worker/language data loads from `cdn.jsdelivr.net` at runtime when capturing a package label (requires internet access during OCR).
- **Standalone Analytics / Reports Page**: Sales history with search and dashboard KPI alerts are implemented; a dedicated Daily/Monthly/All-Time revenue reports page and PWA manifest/service worker remain optional future enhancements.
- **Logo Storage on Ephemeral Hosts**: Uploaded logos are stored in `static/uploads/logos/`; on ephemeral PaaS filesystems, use persistent disk storage or object storage (e.g., S3/Cloudinary) for permanent logo retention across redeploys.
