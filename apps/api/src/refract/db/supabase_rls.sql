-- OPTIONAL defence in depth for a Supabase-hosted database. Not applied automatically (plain Postgres stays portable).
--
-- Supabase exposes every table in `public` through its REST API to the browser's anon key. Refract never uses that
-- API (the web app talks only to this API, which connects directly as the table owner), so the right posture is:
-- enable row-level security with NO policies. That denies all anon/authenticated REST access, while the API's own
-- connection (the owner role) is unaffected. Tenancy is enforced in the API by workspace_id on every query.
--
--   psql "$REFRACT_DATABASE_URL" -f apps/api/src/refract/db/supabase_rls.sql
ALTER TABLE workspaces         ENABLE ROW LEVEL SECURITY;
ALTER TABLE datasets           ENABLE ROW LEVEL SECURITY;
ALTER TABLE dataset_versions   ENABLE ROW LEVEL SECURITY;
ALTER TABLE runs               ENABLE ROW LEVEL SECURITY;
ALTER TABLE dashboards         ENABLE ROW LEVEL SECURITY;
ALTER TABLE dashboard_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE share_links        ENABLE ROW LEVEL SECURITY;
ALTER TABLE alembic_version    ENABLE ROW LEVEL SECURITY;
