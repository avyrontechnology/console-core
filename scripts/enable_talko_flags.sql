-- One-off: enable Talko for existing partners/users BEFORE deploying the strict
-- Talko login check (login now requires user flag AND partner flag; missing = off).
--
-- Run (review first, then run inside the transaction and inspect before COMMIT):
--   docker exec -i console-db psql -U jaggerbomb -d userservice < scripts/enable_talko_flags.sql
--
-- Narrow the WHERE clauses below if only some partners/users should get Talko.
BEGIN;

INSERT INTO console_partner_config (partner_id, key, value, is_active, history, created_at)
SELECT p.partner_id, 'is_talko_enabled', 'true'::json, true, '[]'::json,
       (extract(epoch FROM now()) * 1000)::bigint
FROM (SELECT DISTINCT partner_id FROM console_users WHERE partner_id IS NOT NULL) p
ON CONFLICT (partner_id, key) DO UPDATE
  SET value = 'true'::json, updated_at = (extract(epoch FROM now()) * 1000)::bigint;

INSERT INTO console_user_config (user_id, key, value, is_active, history, created_at)
SELECT u.id, 'is_talko_enabled', 'true'::json, true, '[]'::json,
       (extract(epoch FROM now()) * 1000)::bigint
FROM console_users u
WHERE u.is_active
ON CONFLICT (user_id, key) DO UPDATE
  SET value = 'true'::json, updated_at = (extract(epoch FROM now()) * 1000)::bigint;

-- Verify: every active user should show talko_user = true and talko_partner = true.
SELECT u.email,
       (SELECT value::text FROM console_user_config c WHERE c.user_id = u.id AND c.key = 'is_talko_enabled') AS talko_user,
       (SELECT value::text FROM console_partner_config p WHERE p.partner_id = u.partner_id AND p.key = 'is_talko_enabled') AS talko_partner
FROM console_users u WHERE u.is_active ORDER BY u.email;

COMMIT;
