# StockSphere — Project Status

**Current Development Phase:** Phase 6 Complete — Final Testing, Production Hardening & Documentation Done (Ready for Deployment & Manual Phone Camera Verification)

## 1. Master Feature Checklist & Status
- [x] Public welcome homepage (`/`)
- [x] Multi-shop registration & login (`/register`, `/login`, `/logout`)
- [x] Multi-tenant architecture (`shop_id` isolation across all tables & routes)
- [x] Role-based access foundation (`admin`, `manager`, `cashier`)
- [x] Product management (CRUD, search by name/code/barcode, category filter, sort, pagination, image URL)
- [x] Category management (seeded Grocery & Stationery categories + custom per-shop categories)
- [x] Measurement units (Piece, Packet, Bottle, Box, Kilogram, Gram, Litre, Millilitre, Dozen) & decimal stock support
- [x] Expiry tracking (Expired, Expiring in 7 days, Expiring in 30 days)
- [x] Low-stock & out-of-stock detection + dashboard alerts
- [x] Supplier management (CRUD, search, product association)
- [x] Administrator dashboard with clickable KPI cards
- [x] Manufacturer barcode/QR scanning & external product lookup (Phase 3)
- [x] Unique StockSphere QR generation & stock management via QR (Phase 4)
- [x] Sales & POS billing + printable bills (Billing / POS Module)
- [x] Shop Profile & Settings — GST, logo upload, password change, admin-only access (Phase 5)
- [ ] Reports & analytics (Daily, Monthly, All-Time) (Phase 3+)
- [ ] PWA support (`manifest.json`, `sw.js`, icons) (Phase 3+)
- [ ] Execute SQLite-to-StockSphere data migration & verify records (Final Phase)

## 2. Tested Features
- Multi-shop registration, login, and strict shop-to-shop tenant isolation.
- Product creation, editing, soft-deletion, search, category filtering, status filtering, and decimal stock quantities.
- Expiry alerts (expired, 7-day, 30-day) and low-stock / out-of-stock alerts.
- Supplier creation, listing, and product association.
- Dashboard KPI card rendering.
- Manufacturer barcode lookup API (`/api/products/lookup`), shop-scoped duplicate detection, external lookup fallback, and cross-shop barcode isolation.
- Phase 4 Internal QR Code System: unique `SSQR-<shop_id>-<12-hex>` generation & legacy backfill, PNG image/download/print label endpoints, `/qr-scanner` mobile/desktop UI + manual entry, `/qr/<token>` & `/api/qr/<token>` resolution with invalid (`400`), missing/deleted (`404`), and cross-shop unauthorized (`403`, zero product leak) handling, decimal `stock_in` / `stock_out` / `set_stock` updates with insufficient-stock guard, and `stock_movements` audit history.
- Headless Edge (Chromium) decoded the real Flask-generated QR PNG via `ZXingBrowser.BrowserMultiFormatReader.decodeFromCanvas()` with zero JS errors (`OK`).
- Billing / POS Module (`blueprints/billing.py`, `templates/billing.html`, `templates/sales_history.html`, `templates/invoice.html`): navigation link, product search by name/code/barcode/QR, multi-item cart with quantity editing/removal, auto-calculated subtotal/discount/grand total, unique `INV-YYYYMMDD-<shop_id>-<6-hex>` invoice generation, transactional checkout with atomic stock deduction and `stock_movements` logging, insufficient-stock & discount rollback protection, printable customer invoice, Sales History with invoice/customer search, and strict shop-level tenant isolation. All automated tests passed (including `qr.qr_scanner` route verification).
- Phase 5 Shop Profile & Settings (`blueprints/settings.py`, `templates/settings.html`): admin-only (`role_required("admin")`) Shop Profile editing (name, business type, owner, email, phone, address, optional 15-char GST), validated PNG/JPG/WEBP logo upload (≤ 2 MB, Pillow verified, stored in `static/uploads/logos/`), secure password change, updated shop details & logo on dashboard and printed invoices, strict tenant isolation, and regression checks passed across products, suppliers, billing, sales, QR, and barcode lookup.
- Phase 6 Final Testing, Hardening & Docs (`app.py`, `config.py`, `.env.example`, `requirements.txt`, `README.md`): disabled hardcoded Flask `debug=True` (now controlled by `FLASK_DEBUG`, defaulting to `0`), added `MAX_CONTENT_LENGTH=5MB`, verified local DB `PRAGMA integrity_check=ok`, non-destructive SQLite backup/restore, all 35 registered routes, all navigation links returning HTTP `200`, and end-to-end automated tests across all modules.

## 3. Known Issues & Scanner Verification
- **Android Rear Camera Scanner (`templates/product_form.html`, `static/js/zxing-browser.min.js`)**:
  - Uses `facingMode: { exact: "environment" }` first, with graceful fallback (`exact` -> `ideal: "environment"` -> `{ video: true }`) and a rear-preferred camera selector (`#cameraSelect`) when multiple cameras exist.
  - Fixed a silent bug where `ZXingBrowser.DecodeHintType` is `undefined` in `@zxing/browser@0.1.5` UMD (now uses verified numeric keys `2` = `POSSIBLE_FORMATS`, `3` = `TRY_HARDER`).
  - Fixed a potential `0×0` capture-canvas race in ZXing's `decodeFromStream` by acquiring the camera stream directly, explicitly waiting for `video.readyState >= 2 && video.videoWidth > 0 && video.videoHeight > 0`, and running a single non-overlapping `setTimeout` decode loop (`runSingleDecodeTick`) against a reusable canvas matching native frame resolution.
  - Switched preview video CSS to `object-fit: contain` so Android portrait preview matches the exact frame decoded by ZXing; added mobile-friendly touch controls, aiming frame overlay, and direct `track.applyConstraints` torch toggle + `focusMode: "continuous"` when supported.
  - Automatic shutdown on first valid decode populates `#f_barcode` and `#manualBarcodeInput`, calls `/api/products/lookup` (relative same-origin URL), fills available product fields, and displays the result.
- **HTTPS Tunnel Readiness (`app.py`, `config.py`)**:
  - Enabled `ProxyFix` (`X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Forwarded-For`, `X-Forwarded-Prefix`) when `TRUST_PROXY=1` (default) for HTTPS tunnels, plus optional `SSL_ADHOC=1` fallback using Werkzeug ad-hoc SSL (`cryptography` installed).
  - Fixed `blueprints/products.py` `_parse_product_form` so `manufacturing_date`, `batch_number`, and `mrp` are returned and persisted on create/edit.
- **Preserved Features**: Manual barcode entry, USB HID keyboard-wedge scanner, `Inspect Last Frame`, package OCR (`static/js/tesseract.min.js` + `/api/products/parse-ocr`), authentication, and tenant isolation all remain active.
- **Automated Tests Passed**:
  - `python -m py_compile` passed on `app.py`, `config.py`, `database.py`, `blueprints/auth.py`, `blueprints/products.py`, `blueprints/suppliers.py`.
  - Isolated SQLite test suite passed: schema migration (`manufacturing_date`, `batch_number`, `mrp`), static assets (`zxing-browser.min.js`, `tesseract.min.js`), auth guards (`302`), `/products/add` markup (no CDN/localhost URLs), mocked `/api/products/lookup` + caching, shop-scoped duplicate detection, tenant isolation, product create/edit persistence, cross-shop edit blocking, and `/api/products/parse-ocr`.
  - Headless Microsoft Edge (Chromium) verified rendered `scanner_inline.js` initialized with zero syntax/runtime errors and `ZXingBrowser.BrowserMultiFormatReader` decoded a rendered EAN-13 `8909081018954` canvas (`FMT=7`, `EXP_EAN13=7`, confirming `DecodeHintType` is `undefined` in UMD and numeric hint keys work).
- **Barcode Lookup Service Fix (`blueprints/products.py`, `templates/product_form.html`)**:
  - **Root cause**: `_query_open_facts()` called `resp.raise_for_status()`, turning Open*Facts HTTP `404` responses (returned for missing items and products in a different database type) into `requests.HTTPError`, which exited the outer `try/except` loop immediately, skipped fallback providers, and returned HTTP `503` `"Lookup service unavailable"`.
  - **Fixes**: Handled HTTP `404`, `429`, `5xx`, timeouts (`(3.5, 5.0)`), network errors, and invalid JSON per provider; added **Open Beauty Facts** and **UPCitemdb** fallbacks after Open Food Facts and Open Products Facts; URL-encoded barcodes, skipped all-zero dummy/non-numeric codes from external GTIN calls; added fallback name keys (`product_name_en`, `generic_name_en`, `abbreviated_product_name`); implemented bounded TTL caching (24h found, 10m definitive `not_found`, never caching transient outages); updated frontend to detect session expiry/HTML redirects and distinguish `not_found` (`"Product not found in barcode database. Please enter details manually."`) from `unavailable`.
  - **Test results**: Mocked unit suite passed all 8 cases (400 validation, dummy/SKU skip, OFF 404 → Open Products Facts fallback + cache, timeout/429/invalid JSON → UPCitemdb fallback, EAN-8 miss → HTTP 200 `not_found` + negative cache, all-offline → HTTP 503 `unavailable` uncached, product create + tenant isolation). Live test via Flask `test_client()` succeeded across EAN-13 (`8909081018954`, `8901491101837`, `4006381333931`, `9999999999999`), UPC-A (`036000291452`), EAN-8 (`96385074` via UPCitemdb fallback), and Code 128 SKU (`SKU-1234` → `not_found`). Headless Edge JS syntax check passed (`OK`).
- **Physical Verification Pending**: Live scanning of physical barcode `8909081018954` using an Android phone's rear camera over HTTPS has NOT yet been performed and is required before starting Phase 4. Note: `static/js/tesseract.min.js` still references `cdn.jsdelivr.net` for its worker/language data at runtime on OCR capture (requires internet on the phone for OCR).
