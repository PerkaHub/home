-- Вызываю от владельца схемы после создания отдельной роли dom_app.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO dom_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO dom_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO dom_app;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM dom_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM dom_app;
