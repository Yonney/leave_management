-- Adjust passwords before running. Execute as a postgres superuser.
-- psql -U postgres -f init_db.sql

DO $$ BEGIN
   PERFORM 1 FROM pg_roles WHERE rolname = 'leave_user';
   IF NOT FOUND THEN
      CREATE ROLE leave_user LOGIN PASSWORD 'changeme';
   END IF;
END $$;

DO $$ BEGIN
   IF NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'leave_mgmt') THEN
      CREATE DATABASE leave_mgmt OWNER leave_user;
   END IF;
END $$;

GRANT ALL PRIVILEGES ON DATABASE leave_mgmt TO leave_user;
