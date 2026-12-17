# Pharmacy Inventory & FEFO Management System

A beginner-friendly, auditable pharmacy inventory management web application built with **Python + Django**, **PostgreSQL** (with zero-config SQLite support for quick local evaluation), **OpenPyXL** (Excel export), and **WeasyPrint** (PDF export).

## Core Features

### Data Model & Auditability
- **Users (`inventory.User`)**: Name, email and/or phone login, hashed password, role (`OWNER` / Admin, `PHARMACIST`), and active status.
- **Products (`inventory.Product`)**: Brand name, generic name, category, unit (`tablet`, `bottle`, `strip`, `capsule`, `box`, `tube`, `vial`, `sachet`), barcode, reorder level, and selling price.
- **Batches (`inventory.Batch`)**: Per-batch expiry date, supplier, and cost price (`unique_together = (product, batch_number)`).
- **Suppliers (`inventory.Supplier`)**: Name, contact details, and payment/delivery terms.
- **Stock Movements (`inventory.StockMovement`)**: Append-only immutable ledger (`RECEIVED`, `SOLD`, `ADJUSTED`, `EXPIRED`, `RETURNED`) recording `performed_by` and `created_at`. Live batch and product quantities are computed strictly by summing `StockMovement.quantity_delta`.
- **Audit Log (`inventory.AuditLog`)**: Tracks who changed what across user management, products, suppliers, stock receipts, FEFO sales, adjustments, expiry write-offs, and stock takes.

### Roles & Access Control
- **Admin (`OWNER`)**: Full access, including cost prices, gross profit/margin analytics, user management, and the system audit log.
- **Pharmacist (`PHARMACIST`)**: Manage products & suppliers, receive deliveries, dispense/sell stock (FEFO), and view/export operational reports (no user management, no audit log, no cost/profit valuation).

### Inventory Workflows
- **Receive Stock**: Log supplier deliveries by batch number, expiry date, quantity, and cost price.
- **FEFO Selling / Dispensing**: Automatically allocates and deducts non-expired batches with the **earliest expiry date first** inside an atomic database transaction with live preview and barcode lookup.
- **Stock Adjustments & Returns**: Requires a reason (`Damage`, `Theft`, `Count Correction`, `Breakage / Spillage`, `Other`) and blocks adjustments below zero.
- **Alerts**: Low stock & out-of-stock alerts (based on sellable non-expired stock) and per-batch expiry alerts at **Expired**, **30**, **60**, and **90** days with one-click expired write-off.
- **Stock Take**: Snapshot system batch counts, record physical counts with live variance calculation, and post `Count Correction` adjustments atomically.

### Reports & Exports (Excel `.xlsx` & PDF `.pdf`)
1. Current Stock Value (with Cost/Profit columns for Owner only)
2. Low Stock & Out-of-Stock List
3. Near-Expiry & Expired Stock (30 / 60 / 90 days)
4. Fast & Slow Movers (configurable 7 / 30 / 90-day velocity)
5. Stock Movement History per Product

---

# Running Offline & Online (Laptop, Computer & Phone)

### Option 1 (Recommended for Zero-Internet Phones & Laptops): True Offline-First App (`docs/` / GitHub Pages)
The `docs/` folder is a complete **offline-first installable PWA** (IndexedDB + Service Worker cache) that requires **no Render/backend deployment** and **opens & runs with zero internet** after installing on Windows, macOS, Linux, Android, or iPhone:
1. Push to GitHub and enable **Settings → Pages → Source: Deploy from a branch (`main` / `/docs`)**.
2. Send your GitHub Pages link (e.g. `https://<username>.github.io/<repo>/`) to anyone.
3. They open the link once and tap **Install App** (or **Share → Add to Home Screen** on iPhone).
4. After installing, it opens and runs completely offline on their device (default Admin login: `admin@pharmacy.local` / `Password123!`), with JSON backup/restore built in.

### Option 2: Shared Multi-User Django Server (Zero Browser Storage)
This Django backend never stores inventory, sales, or patient data in the browser (`localStorage`, `IndexedDB`, or browser HTTP cache). It runs as a responsive web app accessible simultaneously from any laptop, desktop computer, or phone.

### 1. Local, Wi-Fi / LAN & Instant Public Share Link (No Render / Cloud Deploy Needed)
Uses SQLite with WAL mode enabled so multiple pharmacy counters and phones can work concurrently without deploying to Render:
```bash
# Laptop/computer only (http://127.0.0.1:8000)
./run_offline.sh

# Laptop + Phone + other counters on local Wi-Fi (http://<local-ip>:8000)
./run_offline.sh --lan

# Instant Public HTTPS Share Link (works anywhere on laptop, computer, Android & iPhone)
./run_offline.sh --share
# or ./share_and_run.sh (Windows: double-click share_and_run.bat)
```
You can also click **Start Live Install Link** directly inside **Share, Install & Backup** (`/sync/`) while running locally. It creates a live `https://...` install link (`/install/`) and QR code without deploying anywhere — anyone you send the link to can install it like a normal app on Windows, macOS, Linux, Android, or iPhone.

### Default Admin Account (and Reset Command)
To reset the database (clear all users, inventory, and logs) and create one clean default Admin user:
```bash
python3 manage.py reset_default_user
```
Default login:
- **Admin**: `admin@pharmacy.local` / `Password123!`

### Demo Credentials (created by `seed_pharmacy`)
- **Admin**: `owner@pharmacy.local` or `+15550101` / `Password123!`
- **Pharmacist**: `pharmacist@pharmacy.local` or `+15550102` / `Password123!`

---

### 2. Cloud / Internet Deployment (Access from Anywhere via HTTPS)

#### Option A: Render (1-click Blueprint via `render.yaml`)
Push this repository to GitHub/GitLab and create a **New Blueprint** in Render — `render.yaml` provisions the PostgreSQL database, runs migrations, collects static assets, configures HTTPS, and checks `/health/`.

#### Option B: Docker Compose
```bash
docker compose up --build
```
Then in another terminal:
```bash
docker compose exec web python manage.py seed_pharmacy
```

#### Option C: Production Server / PaaS (PostgreSQL + Gunicorn + WhiteNoise)
1. Copy `.env.example` to `.env` (automatically loaded on startup by `settings.py`).
2. Set `APP_MODE=online`, `DEBUG=False`, `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `HTTPS_ENABLED=True` (if behind HTTPS), and `DATABASE_URL` (or `DB_ENGINE=postgres` + `DB_*`).
3. Start the production server:
```bash
./run_online.sh
```

---

### 3. Shareable Install Link & One-Click Laptop/PC Installers
- **Install from a Browser Link (Laptop, Computer, Android, iPhone)**: Open the **Share, Install & Backup** page (`/sync/`) to copy the shareable URL or scan the QR code. Because the app serves a PWA manifest (`/static/manifest.json`) and network-only Service Worker (`/sw.js`, zero browser data storage), Chrome/Edge on Windows/Mac/Linux/Android and Safari on iPhone/iPad can install it straight to the desktop or home screen.
- **Standalone Offline Installer (for another PC/Laptop)**: Send this folder/repo to another computer and run:
  - **Windows**: double-click `install_and_run.bat`
  - **macOS / Linux**: run `./install_and_run.sh`

---

### 4. Automatic Cloud Storage Backup & Online Sync
Keep working offline during internet outages on your local server (`db.sqlite3` in WAL mode), and automatically back up whenever internet is connected:

- **Option A — Cloud Object Storage (AWS S3, Cloudflare R2, Supabase Storage S3, Backblaze B2)**:
  Open **Share, Install & Backup** (`/sync/`) as Admin and enter your S3 endpoint URL, bucket, region, access key, and secret key. When `./run_offline.sh` runs, the background watcher checks for changes and uploads compressed hot snapshots (`.sqlite3.gz`) automatically whenever internet is available.
- **Option B — Server-to-Server Live Sync**:
  1. **On the Online Server**: set `SYNC_API_TOKEN=<strong-random-secret>` in `.env`.
  2. **On the Offline Local Server**: enter the Online Server URL and token on `/sync/` (or set `SYNC_REMOTE_URL` and `SYNC_API_TOKEN` in `.env`).
  3. Trigger manually from `/sync/` or let the automatic watcher (`python3 manage.py sync_remote --watch --interval 60`) sync whenever internet is available.

---

## Running Tests
```bash
python3 manage.py test
```
