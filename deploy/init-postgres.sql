-- Run by the pgvector entrypoint on a NEW local volume only.
-- Keep the bootstrap superuser separate from the API and worker.
\set ON_ERROR_STOP on
\getenv app_password APP_DB_PASSWORD
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE ROLE videomind_app LOGIN PASSWORD :'app_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE SCHEMA videomind AUTHORIZATION videomind_app;
REVOKE ALL ON SCHEMA videomind FROM PUBLIC;
ALTER ROLE videomind_app IN DATABASE videomind SET search_path = videomind, public;
COMMIT;
