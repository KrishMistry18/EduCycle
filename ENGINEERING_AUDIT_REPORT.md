# EduCycle — Engineering Integrity, Security & Portfolio Readiness Audit Report

**Audit Date:** 2026-12-31  
**Repository:** `https://github.com/KrishMistry18/EduCycle`  
**Live URL:** `https://edu-cycle-five.vercel.app/`  
**Remediation Branch:** `audit/security-integrity-remediation` (base: `main` at `f3f7f23`)

---

## 1. Executive Summary

Independent inspection of the codebase, git history, local SQLite database, dependencies, and live Vercel endpoints identified **critical security, transactional integrity, payment handling, credential hygiene, and feature-honesty defects**. All code-level defects were remediated on a separate branch (`audit/security-integrity-remediation`) because new backward-compatible database migrations (`0009_webhookevent_item_stock_quantity_and_more.py`) were added and automatic WSGI migration was intentionally removed.

Existing uncommitted user files (`upload_missing_images.py`, `check_urls.py`, `cloudinary_script.py`, `fetch_html.py`, `list_cloudinary.py`, `upload_exact_names.py`) were preserved untouched and **not** staged or committed.

---

## 2. Original Findings & Remediations

| ID | Severity | Finding & Root Cause | Remediation | Key Files |
|---|---|---|---|---|
| **SEC-01** | **Critical** | Uncommitted local scripts (`upload_missing_images.py`, `check_urls.py`, `cloudinary_script.py`, `list_cloudinary.py`, `upload_exact_names.py`) contain hardcoded Cloudinary credentials. `edycycle-2b8e7-firebase-adminsdk-*.json` exists locally (gitignored, not in git history). | Did NOT commit or display secrets. Added script filenames and `*-firebase-adminsdk-*.json`, `*.pem`, `*.key` to `.gitignore`. Documented owner-side rotation steps below. | `.gitignore` |
| **SEC-02** | **Critical** | Unauthenticated `/fix-images/` URL allowed anyone to overwrite `Item.image1` database paths. | Removed route from `EduCycle/urls.py` and deleted `fix_images()` view. Added regression test asserting HTTP `404`. | `EduCycle/urls.py`, `hub/views.py`, `hub/tests.py` |
| **SEC-03** | **Critical** | `EduCycle/wsgi.py` executed `call_command('migrate', '--noinput')` on every cold start and returned full `traceback.format_exc()` in HTTP 500 bodies. | Replaced with minimal clean WSGI entry point; migrations must be run explicitly during release. | `EduCycle/wsgi.py` |
| **SEC-04** | **Critical** | Hardcoded fallback `SECRET_KEY`, missing `Secure`/`HttpOnly` cookie flags, wildcard `ALLOWED_HOSTS` (`.vercel.app`, `.now.sh`), and credentialed wildcard CORS regex (`^https://.*\.vercel\.app$`). | Required `SECRET_KEY` env var in production (`ImproperlyConfigured`), ephemeral random key locally, called `load_dotenv()`, tightened `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`/`CORS_ALLOWED_ORIGINS`, enabled `SESSION_COOKIE_HTTPONLY`, `SAMESITE='Lax'`, `SECURE` in prod, HSTS, `X_FRAME_OPTIONS='DENY'`. | `EduCycle/settings.py`, `.env.example` |
| **SEC-05** | **Critical** | `ItemViewSet` lacked object-level ownership (`PUT`/`PATCH`/`DELETE` any user's item); `UserViewSet` exposed `User.objects.all()` (list/edit/delete other accounts); `OrderViewSet` allowed `POST`/`PATCH` order forging; `UserSerializer` leaked seller emails on public `/api/items/`; `ReviewViewSet` allowed unverified/cross-user reviews. | Added `IsSellerOrReadOnly`, `IsReviewOwnerOrReadOnly`, `IsOrderParticipant`, `IsSelfOrStaff`; introduced `UserPublicSerializer` omitting `email`; converted `OrderViewSet`, `CartViewSet`, `NotificationViewSet`, `ReportViewSet` to least-privilege mixins. | `hub/permissions.py`, `hub/serializers.py`, `hub/api_views.py` |
| **PAY-01** | **Critical** | `process_cod_payment` passed nonexistent `payment_method='cod'` to `Payment.objects.create()` (crashed with `TypeError`); `create_razorpay_order` returned fake mock order IDs when SDK was missing; `razorpay_webhook` skipped HMAC signature verification and referenced undefined `settings.RAZORPAY_WEBHOOK_SECRET`; Stripe/Razorpay webhooks lacked amount/currency/buyer/replay checks; refund accepted GET requests. | Added `Payment.payment_method`, `provider_order_id`, `provider_payment_id`, `WebhookEvent` replay table, `Order.payment_status`. Both online gateways now fail closed (`503`) when SDK/keys/secrets are missing. Full signature, amount, currency, buyer, and order-binding verification implemented. COD explicitly stays `cod_pending` / `pending`. POST-only enforced. | `hub/payment_views.py`, `hub/models.py`, `hub/templates/hub/payment.html`, `hub/templates/hub/payment_history.html` |
| **TXN-01** | **High** | Checkout lacked `transaction.atomic()`, row locking, stock tracking, self-purchase rejection, inactive/swap-only guards, idempotency, and Decimal arithmetic (`0` int). Cancellation did not restore stock. Order status transitions were unchecked. | Created `hub/marketplace_service.py` with `transaction.atomic()`, `select_for_update()` (ordered by item ID), conditional atomic `F('stock_quantity') - qty`, `idempotency_key` unique constraint, `stock_restored` single-execution guard, immutable `price_at_time` snapshots, explicit `ALLOWED_STATUS_TRANSITIONS`, and DB `CheckConstraint`s. | `hub/marketplace_service.py`, `hub/models.py`, `hub/migrations/0009_*`, `hub/views.py`, `hub/api_views.py` |
| **SEC-06** | **High** | Stored/reflected XSS in `chatbot.html` (`innerHTML` with raw message text) and `item_list.html` search suggestions; CSRF GET state changes (`add_to_cart`, `remove_from_cart`, `mark_notification_read`, `mark_all_notifications_read`); chatbot history IDOR via arbitrary `session_id`; open redirect risk on login. | Switched chatbot/search DOM rendering to `textContent`; enforced `@require_POST` + CSRF on state-changing endpoints; isolated chat history to `request.session['chat_session_id']`; validated login `next` URL via `url_has_allowed_host_and_scheme`; added Pillow image validation & allowed extensions (`.jpg`, `.jpeg`, `.png`, `.webp`, max 5 MB). | `hub/templates/hub/chatbot.html`, `hub/templates/hub/item_list.html`, `hub/views.py`, `hub/validators.py`, `hub/forms.py` |
| **BUG-01** | **High** | Live production `https://edu-cycle-five.vercel.app/` returned HTTP `500` on `/`, `/items/`, `/api/items/`, `/fix-images/`, while `/chatbot/` returned `200` (because `chatbot()` caught DB errors). | Root cause is outside repo code (Vercel env / Supabase DB connectivity or schema mismatch). Requires owner-side log check and DB verification. | Live Vercel environment |
| **BUG-02** | **High** | Broken templates: `cart.html`/`checkout.html` referenced `cart_item.total_price` (missing); `cart()` omitted `total`; `order_detail.html` referenced nonexistent `order.item`/`order.quantity`/`order.phone_number`; `edit_review.html` and `delete_review.html` did not exist (`TemplateDoesNotExist`); `profile.html` used `$` instead of `₹`; `item_list.html` JS crashed on missing `id="search"`; `base.html`/`notifications.html`/`payment_history.html` JS crashed when no CSRF input existed on page; `payment.html` had duplicate `id="upi"` and placeholder logo URL. | Fixed all templates, created missing review templates, standardized `₹` currency, added global `getCsrfToken()` meta helper in `base.html`, added swap UI templates (`swaps.html`, `propose_swap.html`), added dark/light CSS theme toggle, fixed mobile overflow. | `hub/templates/hub/*.html` |
| **HON-01** | **Medium** | Chatbot claimed "AI assistant" and "real-time support" despite being deterministic keyword matching. `about_us.html` showed fabricated stats (`500+ Happy Students`, `1000+ Items Traded`, `95% Satisfaction`). README claimed Firebase Realtime DB & Firebase Storage even though zero source files import `firebase_admin`. Price suggester labeled rule-based math as AI. | Relabeled chatbot clearly as `Rule-Based FAQ (No LLM)`; removed fabricated stats/team cards; rewrote `README.md` with actual verified stack; added `"method": "rule_based_estimate"` to price estimator; added session-isolated `/demo/` recruiter preview. | `hub/chatbot.py`, `hub/api_views.py`, `hub/demo_views.py`, `hub/templates/hub/about_us.html`, `README.md` |
| **MED-01** | **Medium** | `dj3-cloudinary-storage==0.0.6` passed the deprecated `folder` parameter instead of `asset_folder`, risked misplacing uploads under Cloudinary Dynamic Folders mode, and lacked least-privilege `Contributor` safeguards (`overwrite=False`, skipping `destroy()`). | Implemented `hub.storage.DynamicFolderCloudinaryStorage`: uses `asset_folder`, `use_asset_folder_as_public_id_prefix=True`, `unique_filename=True` + UUID suffix, `overwrite=False`, preserves existing `item_images/...`, `media/...`, root-folder `public_id`s, and absolute URLs; skips `destroy()` when `CLOUDINARY_ALLOW_DELETE=False`; disables Admin API `listdir()`; added 8 regression tests. | `hub/storage.py`, `EduCycle/settings.py`, `.env.example`, `upload_missing_images.py`, `hub/tests.py` |
| **DEP-01** | **Medium** | `requirements.txt` pinned `gunicorn==21.2.0` (CVE-2024-6827, CVE-2024-1135 request smuggling), unpatched `Django==5.2`, and unused packages (`drf-yasg`, `django-ratelimit`). | Updated `requirements.txt` to `Django>=5.2.1,<5.3`, `gunicorn>=22.0.0`, `djangorestframework>=3.15.2,<4.0`, removed unused `drf-yasg` and `django-ratelimit`. Verified with `pip-audit` (only `pillow 13.0.0` `CVE-2026-137940`, no fix released, not reachable). | `requirements.txt` |

---

## 3. Database, Firebase & Storage Verification

| Service | Actual Role | Status |
|---|---|---|
| Django ORM + PostgreSQL/Supabase | Primary production database via `DATABASE_URL` | Authoritative when configured; live Vercel returned HTTP 500 on DB queries |
| SQLite (`db.sqlite3`) | Local dev & isolated test database | Local schema migrated to `0009`; 17 items, 7 users, 0 orders locally |
| Cloudinary | Optional media storage (`CLOUDINARY_URL`) | Cloud `dphufuuhb` Dynamic Folders verified: replacement key `EduCycle-Production` (`Media Library User` + folder `Contributor` on `media/item_images`), HTTP `200` role assignment, signed upload verified. Uses custom `hub.storage.DynamicFolderCloudinaryStorage` (`asset_folder`, `overwrite=False`, `CLOUDINARY_ALLOW_DELETE=False`). |
| Local `media/` | Bundled sample item PNGs (17 files) | Served when `DEBUG=True` or `SERVE_MEDIA=True` |
| Firebase (`edycycle-2b8e7`) | **Not actively imported** in application code | Service account JSON sits locally (gitignored, absent from git history) |

Reference security policies created locally (NOT deployed):
- `docs/supabase_rls_template.sql`
- `docs/firebase_rtdb_lockdown.rules.json`
- `docs/firebase_storage_lockdown.rules`

---

## 4. Verification Results

| Check | Command / Method | Result |
|---|---|---|
| Django System Check | `python manage.py check` | **PASS** — 0 issues |
| Migration Consistency | `python manage.py makemigrations --check --dry-run` | **PASS** — No changes detected |
| Automated Regression Suite | `python manage.py test hub --verbosity=2` | **PASS** — 43 passed, 0 failed, 0 skipped |
| Static Assets Collection | `python manage.py collectstatic --noinput --dry-run` | **PASS** — 162 static files |
| Dependency Compatibility | `python -m pip check` | **PASS** — No broken requirements |
| Dependency Security Check | `pip-audit -r requirements.txt --desc` (isolated scratch venv) | **1 advisory (unfixed upstream):** `pillow 13.0.0` (`CVE-2026-137940`, `ImageMath` `INT32_MIN / -1` on crafted mode-`I` TIFF; not reachable because EduCycle never calls `ImageMath` and only accepts JPG/PNG/WEBP) |
| Live Production Probe | Non-destructive HEAD/GET requests to `edu-cycle-five.vercel.app` | **FAIL (pre-existing)** — `/` `/items/` `/api/items/` `/fix-images/` returned HTTP `500`; `/chatbot/` returned `200` |
| Browser Verification | Desktop (1280×800) & Mobile (390×844) local server | Recorded separately in final summary |

**Important Testing Caveat:** Regression tests executed against SQLite in-memory database. Conditional atomic `F()` decrements and idempotency keys are verified, but true PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) must be verified against a real PostgreSQL instance before high-concurrency production traffic.

---

## 5. Remaining Limitations & Manual Owner Actions

1. **Rotate Exposed Local Cloudinary Credentials:** Uncommitted scripts (`upload_missing_images.py`, `check_urls.py`, `cloudinary_script.py`, `list_cloudinary.py`, `upload_exact_names.py`) contain hardcoded Cloudinary secrets. Rotate your Cloudinary API secret in the Cloudinary Dashboard, remove hardcoded values from those scripts, and use `CLOUDINARY_URL` in `.env` / Vercel instead.
2. **Verify Local Firebase Service Account JSON:** `edycycle-2b8e7-firebase-adminsdk-fbsvc-888063912e.json` is gitignored and unused by the app. If no longer needed, revoke/delete the key in GCP/Firebase Console and remove it from disk.
3. **Diagnose Live Vercel HTTP 500:** Check Vercel Runtime Logs for `edu-cycle-five.vercel.app` and confirm `SECRET_KEY`, `DATABASE_URL` (Supabase paused project or wrong password?), and `DB_SSL_REQUIRE` are set correctly.
4. **Apply Migration `0009` Explicitly Before Merging to `main`:** Back up your Supabase database, run `python manage.py migrate` against staging/production explicitly (since WSGI auto-migrate is removed), then merge `audit/security-integrity-remediation` into `main`.
5. **Re-install Upgraded Requirements & Run `pip-audit`:** Run `pip install -r requirements.txt` in a clean venv and execute `pip-audit` to confirm zero known CVEs across transitive packages.
6. **Optional RLS Lockdown:** If Supabase Data API (PostgREST) is enabled, review and apply `docs/supabase_rls_template.sql` in Supabase SQL Editor.
7. **Optional Payment Keys:** Keep Stripe/Razorpay disabled until you configure valid **test-mode** keys and webhook secrets (`STRIPE_*`, `RAZORPAY_*` + `pip install razorpay`).
