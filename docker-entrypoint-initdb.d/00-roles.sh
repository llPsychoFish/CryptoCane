#!/usr/bin/env bash
# CryptoCane Postgres bootstrap: three-role privilege model + separate test database.
#
# Runs once, as the image superuser, on an empty data directory (Postgres only
# executes /docker-entrypoint-initdb.d scripts on first init). DDL/roles live
# here rather than in Alembic because CREATE ROLE needs a superuser, and the
# passwords come from the container environment.
#
# Roles:
#   cryptocane_owner  - owns all schema objects; runs Alembic migrations.
#   cryptocane_ingest - EXECUTE on upsert_closed + SELECT only (never table DML).
#   cryptocane_app    - SELECT only (inspect CLI / read paths).
set -euo pipefail

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${OWNER_PASSWORD:?OWNER_PASSWORD is required}"
: "${INGEST_PASSWORD:?INGEST_PASSWORD is required}"
: "${APP_PASSWORD:?APP_PASSWORD is required}"

psql_super() {
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$1" "${@:2}"
}

echo "00-roles.sh: creating roles cryptocane_owner / cryptocane_ingest / cryptocane_app"
psql_super postgres \
    -v owner_pw="$OWNER_PASSWORD" \
    -v ingest_pw="$INGEST_PASSWORD" \
    -v app_pw="$APP_PASSWORD" <<-'EOSQL'
    CREATE ROLE cryptocane_owner  LOGIN PASSWORD :'owner_pw';
    CREATE ROLE cryptocane_ingest LOGIN PASSWORD :'ingest_pw';
    CREATE ROLE cryptocane_app    LOGIN PASSWORD :'app_pw';
EOSQL

echo "00-roles.sh: creating separate test database cryptocane_test"
# CREATE DATABASE cannot run inside a transaction or DO block, so guard it in shell.
if ! psql_super postgres -tAc "SELECT 1 FROM pg_database WHERE datname='cryptocane_test'" | grep -q 1; then
    psql_super postgres -c "CREATE DATABASE cryptocane_test OWNER cryptocane_owner"
fi

# Per-database ownership, schema grants and default privileges. Default
# privileges are per-database, so this must run against both databases.
for db in "$POSTGRES_DB" cryptocane_test; do
    echo "00-roles.sh: applying ownership, grants and default privileges on $db"
    psql_super "$db" <<-EOSQL
        ALTER DATABASE "${db}" OWNER TO cryptocane_owner;
        REVOKE CREATE ON SCHEMA public FROM PUBLIC;
        GRANT CREATE, USAGE ON SCHEMA public TO cryptocane_owner;
        GRANT USAGE ON SCHEMA public TO cryptocane_ingest, cryptocane_app;
        GRANT CONNECT ON DATABASE "${db}" TO cryptocane_ingest, cryptocane_app;
        ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner IN SCHEMA public
            REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
        ALTER DEFAULT PRIVILEGES FOR ROLE cryptocane_owner IN SCHEMA public
            GRANT SELECT ON TABLES TO cryptocane_ingest, cryptocane_app;
EOSQL
done

echo "00-roles.sh: done"
