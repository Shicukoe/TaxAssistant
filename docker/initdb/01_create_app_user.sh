#!/usr/bin/env bash
# Chạy MỘT lần khi container db dựng volume mới (cơ chế /docker-entrypoint-initdb.d của image Postgres).
# Cùng việc với app/db/create_app_user.sql trên laptop: user riêng taxassistant (không phải superuser), database
# của nó, ba extension cần quyền quản trị. Mật khẩu lấy từ APP_DB_PASSWORD = PGPASSWORD trong .env.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE taxassistant LOGIN PASSWORD :'app_password';
CREATE DATABASE taxassistant OWNER taxassistant;
REVOKE ALL ON DATABASE taxassistant FROM PUBLIC;
\connect taxassistant
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
SQL
