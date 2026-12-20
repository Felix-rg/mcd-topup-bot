#!/bin/sh
set -eu
psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv app_password LIXAFA_PASSWORD
CREATE ROLE lixafa LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE lixafa OWNER lixafa;
REVOKE CONNECT ON DATABASE lixafa FROM PUBLIC;
GRANT CONNECT ON DATABASE lixafa TO lixafa;
SQL
