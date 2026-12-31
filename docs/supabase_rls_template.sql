-- ============================================================================
-- EduCycle — Proposed Supabase PostgreSQL Row-Level Security (RLS) Policy Template
-- ============================================================================
-- STATUS: REFERENCE ONLY — NOT APPLIED AUTOMATICALLY.
-- Review and apply manually in the Supabase SQL Editor ONLY if your Supabase
-- Data API (PostgREST / anon key) is enabled.
--
-- Architecture Note:
-- EduCycle connects to PostgreSQL server-side via Django ORM (`DATABASE_URL`),
-- using the database owner/service role. It does NOT expose Supabase anon/client
-- keys in the browser. Enabling RLS with no anon/authenticated policies ensures
-- the public PostgREST API cannot read or mutate Django application tables.
--
-- Django's service/postgres connection bypasses RLS (when using owner role).
-- Verify connectivity in a staging project before running in production.
-- ============================================================================

ALTER TABLE IF EXISTS auth_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS django_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_userprofile ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_message ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_cart ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_cartitem ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_order ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_orderitem ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_payment ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_webhookevent ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_notification ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_review ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_chatmessage ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_swapproposal ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_watchlist ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_report ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_collegedomain ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_itemview ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS hub_meetuppoint ENABLE ROW LEVEL SECURITY;

-- Explicitly revoke direct PostgREST access from public/anon/authenticated roles.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated;
