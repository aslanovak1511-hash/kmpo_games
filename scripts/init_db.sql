-- Создаёт роль и базу для приложения (идемпотентно).
-- Запускается под суперпользователем postgres:
--   psql -U postgres -h 127.0.0.1 -d postgres \
--        -v db_user=... -v db_pass=... -v db_name=... -f scripts/init_db.sql

\set ON_ERROR_STOP on

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'db_user', :'db_pass')
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = :'db_user'
)
\gexec

SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'db_user', :'db_pass')
\gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'db_user')
WHERE NOT EXISTS (
    SELECT 1 FROM pg_database WHERE datname = :'db_name'
)
\gexec
