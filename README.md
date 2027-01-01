<div align="center">

# EduCycle

### Student Campus Marketplace Platform

[![Django](https://img.shields.io/badge/Django-5.2%20LTS-092E20?style=flat-square&logo=django&logoColor=white)](https://djangoproject.com)
[![DRF](https://img.shields.io/badge/DRF-REST%20API-A30000?style=flat-square)](https://www.django-rest-framework.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-3ECF8E?style=flat-square&logo=postgresql&logoColor=white)](https://supabase.com)
[![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)

*Buy, sell, and propose swaps for textbooks, lab equipment, room decor, and academic essentials within a campus community.*

[Live URL](https://edu-cycle-five.vercel.app/) · [Public Recruiter Demo (`/demo/`)](https://edu-cycle-five.vercel.app/demo/) · [Audit Report](ENGINEERING_AUDIT_REPORT.md)

</div>

> **Live Deployment Status Notice:** During the engineering audit, `https://edu-cycle-five.vercel.app/` returned HTTP `500` on database-backed routes (`/`, `/items/`, `/api/items/`) while `/chatbot/` returned `200`, indicating a Vercel/Supabase environment or connectivity issue requiring owner-side inspection of Vercel logs and `DATABASE_URL`. Remediation changes live on branch `audit/security-integrity-remediation` awaiting coordinated migration approval.

---

## Problem Statement

Students frequently need textbooks, lab coats, calculators, and hostel appliances for a single semester, while seniors graduate with usable items that go to waste. General classifieds lack campus-specific categories, item swap workflows, and clear transaction tracking.

**Target users:** University students buying, selling, or swapping academic gear locally on campus, plus engineers/recruiters inspecting the full-stack application via `/demo/`.

---

## Implemented Features (Verified)

- **Marketplace Discovery:** Browse active listings, keyword search, category filtering, live search suggestions, condition badges, stock visibility, and INR (`₹`) pricing.
- **Listing Management:** Authenticated create/edit/delete strictly scoped to listing owner; validates positive price (or blank for swap-only), stock quantity, image extension, 5 MB max size, and decoded image bytes via Pillow.
- **Atomic Cart & Checkout:** Server-authoritative `Decimal` pricing, self-purchase prevention, inactive/out-of-stock/swap-only guards, conditional atomic stock decrement (`F('stock_quantity') - qty` + `select_for_update()`), idempotency key support, and immutable `OrderItem.price_at_time` snapshots.
- **Order Fulfillment & Cancellation:** Explicit state machine (`pending → confirmed → shipped → delivered` or `cancelled`); buyer/seller isolation; single-execution stock restoration guarded by `stock_restored`.
- **Item Swaps / Barter:** End-to-end web + API workflow (`SwapProposal`) with offered-item ownership verification, duplicate pending checks, receiver accept/reject, proposer cancel, and atomic stock reservation on acceptance.
- **Payments (Fail-Closed):**
  - **Cash on Delivery:** Always available; explicitly recorded as `payment_status='cod_pending'` and `Payment.status='pending'` (never marked paid online).
  - **Stripe (Card):** Enabled only when `stripe` SDK, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_SECRET_KEY`, and `STRIPE_WEBHOOK_SECRET` are set. Verifies official `stripe.Webhook.construct_event` signatures, amount, currency, buyer ID, status, and replays via `WebhookEvent`.
  - **Razorpay (UPI/Wallets):** Disabled honestly unless the `razorpay` package and all three keys/secrets are installed and configured. Verifies `X-Razorpay-Signature` HMAC-SHA256 in constant time (`hmac.compare_digest`), bound `provider_order_id`, exact amount, and replays via `WebhookEvent`.
- **Direct Item Messaging:** Buyer-to-seller messaging tied to an item listing (blocks self-messaging).
- **Verified-Purchase Reviews:** One 1–5 star review per buyer per item, restricted to buyers with a confirmed/shipped/delivered order containing that item. Edit/delete restricted to review author.
- **In-App Notifications:** User-scoped notification inbox with POST-only CSRF-protected read markers and unread badge polling (every page load, not WebSockets).
- **Rule-Based Help Assistant (`/chatbot/`):** Deterministic keyword/pattern-matching FAQ helper with session-isolated chat history and XSS-safe `textContent` rendering. Clearly labeled *Rule-Based FAQ (No LLM)*.
- **Price Estimator API (`/api/ai/suggest-price/`):** Uses a deterministic category/condition heuristic (`method: "rule_based_estimate"`). Only attempts OpenAI if `OPENAI_API_KEY` is explicitly configured and the `openai` package is installed.
- **Public Recruiter Demo (`/demo/`):** Isolated, session-only synthetic marketplace catalog (8 sample student listings), search/filter, demo cart, clearly labeled simulated checkout (zero charges or production marketplace record writes), order history, and one-click reset. Fixed public Cloudinary delivery URLs serve the sample photos without requiring storage API credentials or local untracked media.
- **Dark / Light Theme:** CSS variable theme toggle persisted in `localStorage`.

---

## Architecture Diagram

```mermaid
flowchart LR
    Browser["Browser (Bootstrap 5 + Vanilla JS)"] -->|HTTPS / CSRF| Django["Django 5.2 + DRF (Vercel WSGI / Gunicorn)"]
    APIClient["API Client (JWT Bearer)"] -->|/api/*| Django
    Django -->|Django ORM / select_for_update| DB["PostgreSQL (Supabase) / SQLite (Local)"]
    Django -->|Optional CLOUDINARY_URL| Media["Cloudinary / Local media/"]
    Stripe["Stripe Webhooks"] -->|Signed HMAC| Django
    Razorpay["Razorpay Webhooks"] -->|Signed HMAC-SHA256| Django
    Browser -->|/demo/ (Session Only)| Demo["Isolated Demo State (Zero DB Writes)"]
```

---

## Technology Stack (Verified)

| Layer | Technology | Notes |
|---|---|---|
| Backend | Django 5.2 LTS, Django REST Framework | WSGI deployment (`EduCycle/wsgi.py`, no auto-migrate) |
| Auth | Django Sessions + SimpleJWT (`HS256`) | 30-min access / 7-day rotating refresh tokens; auth route throttling |
| Database | PostgreSQL (Supabase) via `DATABASE_URL`; SQLite locally | Check constraints, unique constraints, atomic transactions |
| Media Storage | Local `media/` or Cloudinary Dynamic Folders (`CLOUDINARY_URL`) | Custom `hub.storage.DynamicFolderCloudinaryStorage` (`asset_folder`, `overwrite=False`); `firebase_admin` is **not** imported |
| Static Files | WhiteNoise (`CompressedStaticFilesStorage`) | Bundled via `collectstatic` |
| Payments | Stripe SDK, Razorpay (optional SDK), Cash on Delivery | Online gateways fail closed when unconfigured |
| Frontend | Django Templates, Bootstrap 5.3, Font Awesome 6, Vanilla JS | Responsive mobile/desktop + dark/light toggle |
| Deployment | Vercel (`@vercel/python`) or Docker Compose | Explicit migration release step required |

---

## Security Controls

- Fail-closed `SECRET_KEY` in production (`ImproperlyConfigured` if missing when `VERCEL` or `PRODUCTION=True`); no hardcoded secret fallback.
- Safe HTTP-only `Lax` session/CSRF cookies with `Secure` enforced in production; HSTS, `X-Frame-Options: DENY`, `nosniff`, strict referrer policy.
- Explicit `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, and `CORS_ALLOWED_ORIGINS` (removed wildcard `*.vercel.app` credentialed CORS).
- Removed unauthenticated `/fix-images/` admin mutation route and raw WSGI traceback HTTP 500 disclosure.
- Object-level authorization on listings, reviews, orders, messages, notifications, swaps, and user records; seller emails omitted from public item/review serializers.
- POST-only state-changing endpoints for cart mutations, cancellations, status updates, notification reads, payments, and refunds.
- Open-redirect protection on login (`url_has_allowed_host_and_scheme`).
- XSS protection via `textContent` rendering in chatbot and search suggestions.
- Database `CHECK` constraints (`price >= 0`, `total_amount >= 0`, `quantity >= 1`, `rating 1..5`) and partial `UNIQUE` constraints (`idempotency_key`, `stripe_payment_intent_id`, `provider_payment_id`, `(provider, event_id)` on `WebhookEvent`).
- Reference lockdown policies included under `docs/` (`supabase_rls_template.sql`, `firebase_rtdb_lockdown.rules.json`, `firebase_storage_lockdown.rules`) — **not deployed automatically**.

---

## Local Setup

```powershell
git clone https://github.com/KrishMistry18/EduCycle.git
cd EduCycle
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env (leave DATABASE_URL empty to use local SQLite)
python manage.py migrate
python manage.py runserver
```

- Marketplace: `http://127.0.0.1:8000/`
- Public Recruiter Demo: `http://127.0.0.1:8000/demo/`
- Rule-Based FAQ Assistant: `http://127.0.0.1:8000/chatbot/`

---

## Environment Variables (Placeholders Only)

| Variable | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | Production | Django signing & JWT key (generate with `secrets.token_urlsafe(50)`) |
| `DEBUG` | Optional | `False` in production |
| `PRODUCTION` | Optional | Set `True` on non-Vercel prod hosts for strict cookies/HSTS/SECRET_KEY checks |
| `ALLOWED_HOSTS` | Production | Comma-separated hostnames |
| `CSRF_TRUSTED_ORIGINS` | Production | Comma-separated origins with scheme |
| `CORS_ALLOWED_ORIGINS` | Production | Explicit frontend origins allowed to call `/api/` |
| `DATABASE_URL` | Production | PostgreSQL URI (empty = local SQLite) |
| `DB_SSL_REQUIRE` | Optional | Defaults to `True` for PostgreSQL |
| `CLOUDINARY_URL` | Optional | `cloudinary://<API_KEY>:<API_SECRET>@<CLOUD_NAME>` (supports least-privilege `Media Library User` + folder `Contributor`) |
| `CLOUDINARY_MEDIA_PREFIX` | Optional | Public ID prefix (default: `media`) |
| `CLOUDINARY_ASSET_FOLDER` | Optional | Dynamic Folders destination (default: `media/item_images`) |
| `CLOUDINARY_ALLOW_DELETE` | Optional | Defaults to `False` (compatible with `Contributor` keys; skips `destroy()`) |
| `SERVE_MEDIA` | Optional | Defaults to `True` for bundled sample assets |
| `STRIPE_PUBLISHABLE_KEY` | Optional | `pk_test_...` or `pk_live_...` |
| `STRIPE_SECRET_KEY` | Optional | `sk_test_...` or `sk_live_...` |
| `STRIPE_WEBHOOK_SECRET` | Optional | `whsec_...` |
| `RAZORPAY_KEY_ID` | Optional | `rzp_test_...` or `rzp_live_...` (requires `razorpay` package) |
| `RAZORPAY_KEY_SECRET` | Optional | Razorpay API secret |
| `RAZORPAY_WEBHOOK_SECRET` | Optional | Razorpay webhook HMAC secret |
| `DEFAULT_FROM_EMAIL` | Optional | Sender address for console/SMTP emails |
| `ENABLE_PUBLIC_DEMO` | Optional | Defaults to `True` |

---

## Testing & Verification

```powershell
$env:SECRET_KEY = "test-only-local-key"
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test hub --verbosity=2
python manage.py collectstatic --noinput --dry-run
```

**Latest Verified Results (local SQLite test DB):**
- `manage.py check`: **0 issues**
- `makemigrations --check --dry-run`: **No changes detected**
- `manage.py test hub`: **43 passed, 0 failed, 0 skipped** (includes 8 `DynamicFolderCloudinaryStorage` tests)
- `collectstatic --noinput --dry-run`: **162 static files** processed
- `pip check`: **No broken requirements**
- `pip-audit -r requirements.txt`: **1 advisory** — `pillow 13.0.0` (`CVE-2026-137940`, no fix version yet; requires `PIL.ImageMath` divide/modulo on a mode-`I` TIFF — EduCycle never calls `ImageMath` and rejects TIFF uploads)

> Note: Automated checkout concurrency/locking tests run on SQLite and verify conditional atomic `F()` updates and idempotency keys. True PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) must be verified against a real PostgreSQL instance.

---

## Key API Endpoints

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/token/` | Public (throttled) | Obtain JWT access + refresh pair |
| `POST` | `/api/token/refresh/` | Public (throttled) | Rotate & refresh access token |
| `GET` | `/api/items/` | Public | List active items (seller email omitted) |
| `POST` | `/api/items/` | JWT / Session | Create listing owned by caller |
| `PATCH` / `DELETE` | `/api/items/{id}/` | Owner / Staff | Modify or delete own listing |
| `POST` | `/api/items/{id}/add_to_cart/` | Auth | Validated cart addition |
| `GET` | `/api/my-cart/` | Auth | Current user's cart |
| `POST` | `/api/cart/checkout/` | Auth | Atomic idempotent checkout |
| `GET` | `/api/orders/` | Auth | Buyer's orders (read-only) |
| `GET` | `/api/orders/sold/` | Auth | Seller's incoming orders |
| `POST` | `/api/orders/{id}/cancel_order/` | Buyer / Seller / Staff | Cancel & restore stock once |
| `PATCH` | `/api/orders/{id}/update_status/` | Seller / Staff | Enforced fulfillment transition |
| `GET` / `POST` | `/api/swaps/` | Auth | Swap proposals |
| `PATCH` | `/api/swaps/{id}/respond/` | Receiver | Atomic accept / reject swap |
| `GET` / `POST` | `/api/reviews/` | Read public / Verified buyer | Verified-purchase reviews |
| `POST` | `/api/ai/suggest-price/` | Auth | Rule-based resale price estimator |

---

## Known Limitations

- **Production DB outage:** Live Vercel deployment currently returns HTTP `500` on DB-backed pages; owner must inspect Vercel runtime logs and Supabase project status/credentials.
- **SQLite vs PostgreSQL verification:** Concurrency tests ran on SQLite; PostgreSQL `SELECT ... FOR UPDATE` has not yet been executed against a live Postgres server in this environment.
- **Email delivery:** Uses Django console backend (`EMAIL_BACKEND`); contact and bug report forms do not dispatch real emails.
- **Rate limiting:** Uses per-process `LocMemCache` (best-effort on serverless); production multi-instance deployments should use Redis/Upstash or edge WAF rules.
- **Rule-based chatbot:** Deterministic FAQ keyword matching only; no external LLM integration.
- **Razorpay SDK:** Not installed in `requirements.txt` by default; remains disabled until installed and configured.
- **Legacy migration `0008_update_image_paths.py`:** Still contains historical seed image paths; left intact for migration graph continuity.

---

## Future Improvements

- Add PostgreSQL integration tests via GitHub Actions service container.
- Configure Redis-backed caching/rate limiting and Sentry error tracking.
- Add SMTP/Resend transactional email for contact, bug reports, and order alerts.
- Add Django `token_blacklist` for instant JWT logout revocation.
- Complete Cloudinary image cleanup on item deletion (`post_delete` signal).

---

## License

MIT — see [LICENSE](LICENSE).
