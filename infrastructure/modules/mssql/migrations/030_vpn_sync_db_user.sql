-- Migration 030: Ensure VPN sync daemon database user and roles
--
-- The sync daemon on REDACTED connects to Azure SQL using
-- the VM's system-assigned managed identity. This requires a contained database
-- user created from the external (Entra ID) provider.
--
-- This migration is idempotent: it checks for the user before creating it,
-- and grants roles unconditionally (ADD MEMBER is a no-op if already a member).
--
-- NOTE: The user name must match the VM resource name exactly.

IF NOT EXISTS (
    SELECT 1 FROM sys.database_principals
    WHERE name = 'REDACTED'
      AND type = 'E'  -- External user
)
BEGIN
    CREATE USER [REDACTED] FROM EXTERNAL PROVIDER;
    PRINT 'Created database user: REDACTED';
END
ELSE
BEGIN
    PRINT 'Database user REDACTED already exists';
END;

-- Grant required roles for the sync daemon:
--   db_datareader: SELECT on all tables (reconciliation scans)
--   db_datawriter: INSERT/UPDATE/DELETE (MERGE into document_metadata, document_system_state)
--   EXECUTE: stored procedures (sp_sync_all_rules)
ALTER ROLE db_datareader ADD MEMBER [REDACTED];
ALTER ROLE db_datawriter ADD MEMBER [REDACTED];
GRANT EXECUTE TO [REDACTED];

PRINT 'Migration 030 complete: REDACTED has db_datareader, db_datawriter, EXECUTE';
