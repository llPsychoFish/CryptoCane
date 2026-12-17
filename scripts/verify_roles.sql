-- CryptoCane Phase 1 privilege-matrix verification.
--
-- Run with:
--   psql "<dsn>" -v ON_ERROR_STOP=1 -f scripts/verify_roles.sql
-- The script raises an EXCEPTION (non-zero exit) on any violation.
--
-- Uses catalog ACL introspection rather than has_*_privilege('other_role', …)
-- so it stays runnable as the non-superuser owner: PostgreSQL only lets a
-- superuser (or a member of the role) query another role's privileges through
-- has_*_privilege. The effective privileges here are equivalent because the
-- runtime roles hold no role memberships and PUBLIC holds nothing on candles.

\set ON_ERROR_STOP on

\echo 'verify_roles: candles table privileges (runtime roles: SELECT only)'
DO $$
DECLARE
    v_candles   oid := 'public.candles'::regclass;
    v_acl       aclitem[];
    v_role      text;
    v_role_oid  oid;
    v_verb      text;
BEGIN
    SELECT coalesce(relacl, acldefault('r', relowner)) INTO v_acl
      FROM pg_class WHERE oid = v_candles;

    FOREACH v_role IN ARRAY ARRAY['cryptocane_ingest', 'cryptocane_app'] LOOP
        SELECT oid INTO v_role_oid FROM pg_roles WHERE rolname = v_role;
        IF v_role_oid IS NULL THEN
            RAISE EXCEPTION 'role % does not exist', v_role;
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = v_role_oid AND a.privilege_type = 'SELECT'
        ) THEN
            RAISE EXCEPTION '% lacks SELECT on candles', v_role;
        END IF;

        FOREACH v_verb IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'] LOOP
            IF EXISTS (
                SELECT 1 FROM aclexplode(v_acl) a
                 WHERE a.grantee = v_role_oid AND a.privilege_type = v_verb
            ) THEN
                RAISE EXCEPTION '% holds % on candles (must be denied)', v_role, v_verb;
            END IF;
        END LOOP;
    END LOOP;

    -- PUBLIC (grantee 0) must hold no privilege whatsoever on candles.
    IF EXISTS (SELECT 1 FROM aclexplode(v_acl) a WHERE a.grantee = 0) THEN
        RAISE EXCEPTION 'PUBLIC holds a privilege on candles (must be none)';
    END IF;
END $$;

\echo 'verify_roles: function EXECUTE grants (upsert_closed ingest-only, timeframe_interval app)'
DO $$
DECLARE
    v_upsert    regprocedure :=
        'public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric)'::regprocedure;
    v_tf        regprocedure := 'public.timeframe_interval(text)'::regprocedure;
    v_acl       aclitem[];
    v_ingest    oid;
    v_app       oid;
BEGIN
    SELECT oid INTO v_ingest FROM pg_roles WHERE rolname = 'cryptocane_ingest';
    SELECT oid INTO v_app    FROM pg_roles WHERE rolname = 'cryptocane_app';

    -- upsert_closed
    SELECT coalesce(proacl, acldefault('f', proowner)) INTO v_acl
      FROM pg_proc WHERE oid = v_upsert;

    IF NOT EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = v_ingest AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'cryptocane_ingest lacks EXECUTE on upsert_closed';
    END IF;
    IF EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = v_app AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'cryptocane_app holds EXECUTE on upsert_closed (must be denied)';
    END IF;
    IF EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'PUBLIC holds EXECUTE on upsert_closed (default grant not revoked)';
    END IF;

    -- timeframe_interval (inspect CLI needs it as the app role)
    SELECT coalesce(proacl, acldefault('f', proowner)) INTO v_acl
      FROM pg_proc WHERE oid = v_tf;

    IF NOT EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = v_app AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'cryptocane_app lacks EXECUTE on timeframe_interval';
    END IF;
    IF EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'PUBLIC holds EXECUTE on timeframe_interval (default grant not revoked)';
    END IF;
END $$;

\echo 'verify_roles: phase-3 writer EXECUTE grants (ingest+app only, no PUBLIC)'
DO $$
DECLARE
    v_sigs      regprocedure[] := ARRAY[
        'public.record_heartbeat(text,text,text,timestamptz,timestamptz,text)'::regprocedure,
        'public.record_repair(text,text,text,timestamptz,timestamptz,integer,integer,text)'::regprocedure,
        'public.record_alert_event(text,text,text,timestamptz)'::regprocedure,
        'public.insert_headline(text,text,text,timestamptz,timestamptz)'::regprocedure
    ];
    v_sig       regprocedure;
    v_acl       aclitem[];
    v_proconfig text[];
    v_ingest    oid;
    v_app       oid;
BEGIN
    SELECT oid INTO v_ingest FROM pg_roles WHERE rolname = 'cryptocane_ingest';
    SELECT oid INTO v_app    FROM pg_roles WHERE rolname = 'cryptocane_app';

    FOREACH v_sig IN ARRAY v_sigs LOOP
        SELECT coalesce(proacl, acldefault('f', proowner)), proconfig
          INTO v_acl, v_proconfig
          FROM pg_proc WHERE oid = v_sig;

        IF NOT EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = v_ingest AND a.privilege_type = 'EXECUTE'
        ) THEN
            RAISE EXCEPTION 'cryptocane_ingest lacks EXECUTE on %', v_sig;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = v_app AND a.privilege_type = 'EXECUTE'
        ) THEN
            RAISE EXCEPTION 'cryptocane_app lacks EXECUTE on %', v_sig;
        END IF;
        IF EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'
        ) THEN
            RAISE EXCEPTION 'PUBLIC holds EXECUTE on % (default grant not revoked)', v_sig;
        END IF;
        IF v_proconfig IS NULL OR NOT EXISTS (
            SELECT 1 FROM unnest(v_proconfig) c
             WHERE c LIKE 'search_path=public%pg_temp'
        ) THEN
            RAISE EXCEPTION '% search_path must be public, pg_temp (got %)',
                v_sig, v_proconfig;
        END IF;
    END LOOP;
END $$;

\echo 'verify_roles: ownership (cryptocane_owner, not superuser) and search_path'
DO $$
DECLARE
    v_tbl_owner text;
    v_fn_owner  text;
    v_super     boolean;
    v_proconfig text[];
BEGIN
    SELECT r.rolname INTO v_tbl_owner
      FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner
     WHERE c.oid = 'public.candles'::regclass;
    IF v_tbl_owner <> 'cryptocane_owner' THEN
        RAISE EXCEPTION 'candles owner is % (expected cryptocane_owner)', v_tbl_owner;
    END IF;

    SELECT r.rolname INTO v_fn_owner
      FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
     WHERE p.oid =
        'public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric)'::regprocedure;
    IF v_fn_owner <> 'cryptocane_owner' THEN
        RAISE EXCEPTION 'upsert_closed owner is % (expected cryptocane_owner)', v_fn_owner;
    END IF;

    SELECT rolsuper INTO v_super FROM pg_roles WHERE rolname = 'cryptocane_owner';
    IF coalesce(v_super, false) THEN
        RAISE EXCEPTION 'cryptocane_owner is a superuser (must not be)';
    END IF;

    SELECT proconfig INTO v_proconfig
      FROM pg_proc
     WHERE oid =
        'public.upsert_closed(text,text,text,timestamptz,numeric,numeric,numeric,numeric,numeric)'::regprocedure;
    IF v_proconfig IS NULL OR NOT EXISTS (
        SELECT 1 FROM unnest(v_proconfig) c
         WHERE c LIKE 'search_path=public%pg_temp'
    ) THEN
        RAISE EXCEPTION 'upsert_closed search_path must be public, pg_temp (got %)', v_proconfig;
    END IF;
END $$;

\echo 'verify_roles: default privileges for future owner tables (SELECT only)'
DO $$
DECLARE
    v_role      text;
    v_role_oid  oid;
    v_acl       aclitem[];
BEGIN
    FOREACH v_role IN ARRAY ARRAY['cryptocane_ingest', 'cryptocane_app'] LOOP
        SELECT oid INTO v_role_oid FROM pg_roles WHERE rolname = v_role;

        SELECT d.defaclacl INTO v_acl
          FROM pg_default_acl d JOIN pg_roles r ON r.oid = d.defaclrole
         WHERE r.rolname = 'cryptocane_owner'
           AND d.defaclnamespace = 'public'::regnamespace
           AND d.defaclobjtype = 'r';
        IF NOT FOUND THEN
            RAISE EXCEPTION 'no default table privileges row for cryptocane_owner in public';
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = v_role_oid AND a.privilege_type = 'SELECT'
        ) THEN
            RAISE EXCEPTION 'default privileges: % lacks SELECT on future owner tables', v_role;
        END IF;
        IF EXISTS (
            SELECT 1 FROM aclexplode(v_acl) a
             WHERE a.grantee = v_role_oid
               AND a.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
        ) THEN
            RAISE EXCEPTION 'default privileges: % has a write verb on future owner tables', v_role;
        END IF;
    END LOOP;
END $$;

\echo 'verify_roles: phase-3 state tables (runtime roles: SELECT only)'
DO $$
DECLARE
    v_tables    text[] := ARRAY[
        'public.stream_state', 'public.alert_state',
        'public.repair_log', 'public.headlines'
    ];
    v_name      text;
    v_tbl       oid;
    v_acl       aclitem[];
    v_role      text;
    v_role_oid  oid;
    v_verb      text;
BEGIN
    FOREACH v_name IN ARRAY v_tables LOOP
        v_tbl := v_name::regclass;
        SELECT coalesce(relacl, acldefault('r', relowner)) INTO v_acl
          FROM pg_class WHERE oid = v_tbl;

        FOREACH v_role IN ARRAY ARRAY['cryptocane_ingest', 'cryptocane_app'] LOOP
            SELECT oid INTO v_role_oid FROM pg_roles WHERE rolname = v_role;

            IF NOT EXISTS (
                SELECT 1 FROM aclexplode(v_acl) a
                 WHERE a.grantee = v_role_oid AND a.privilege_type = 'SELECT'
            ) THEN
                RAISE EXCEPTION '% lacks SELECT on %', v_role, v_name;
            END IF;

            FOREACH v_verb IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'] LOOP
                IF EXISTS (
                    SELECT 1 FROM aclexplode(v_acl) a
                     WHERE a.grantee = v_role_oid AND a.privilege_type = v_verb
                ) THEN
                    RAISE EXCEPTION '% holds % on % (must be denied)',
                        v_role, v_verb, v_name;
                END IF;
            END LOOP;
        END LOOP;

        IF EXISTS (SELECT 1 FROM aclexplode(v_acl) a WHERE a.grantee = 0) THEN
            RAISE EXCEPTION 'PUBLIC holds a privilege on % (must be none)', v_name;
        END IF;
    END LOOP;
END $$;

\echo 'verify_roles: separate test database exists with CONNECT for ingest'
DO $$
DECLARE
    v_rid    oid;
    v_acl    aclitem[];
    v_ingest oid;
BEGIN
    SELECT oid INTO v_rid FROM pg_database WHERE datname = 'cryptocane_test';
    IF v_rid IS NULL THEN
        RAISE EXCEPTION 'cryptocane_test database is missing';
    END IF;

    SELECT coalesce(datacl, acldefault('d', datdba)) INTO v_acl
      FROM pg_database WHERE oid = v_rid;
    SELECT oid INTO v_ingest FROM pg_roles WHERE rolname = 'cryptocane_ingest';
    IF NOT EXISTS (
        SELECT 1 FROM aclexplode(v_acl) a
         WHERE a.grantee = v_ingest AND a.privilege_type = 'CONNECT'
    ) THEN
        RAISE EXCEPTION 'cryptocane_ingest lacks CONNECT on cryptocane_test';
    END IF;
END $$;

\echo 'verify_roles: ALL CHECKS PASSED'
