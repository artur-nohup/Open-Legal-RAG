-- 007_disable_change_tracking.sql
-- Phase 2 cleanup: remove SQL Change Tracking infrastructure
--
-- Run ONLY after confirming the push-based sync (sync_queue + queue trigger) works correctly.
-- Wait at least 2-3 days of stable operation before running this.
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 007_disable_change_tracking.sql

-- First disable change tracking on the table
IF EXISTS (
    SELECT 1 FROM sys.change_tracking_tables
    WHERE object_id = OBJECT_ID('document_metadata')
)
BEGIN
    ALTER TABLE document_metadata DISABLE CHANGE_TRACKING;
    PRINT 'Disabled change tracking on document_metadata';
END
ELSE
    PRINT 'Change tracking already disabled on document_metadata';

-- Then disable change tracking on the database
IF EXISTS (
    SELECT 1 FROM sys.change_tracking_databases
    WHERE database_id = DB_ID()
)
BEGIN
    ALTER DATABASE CURRENT SET CHANGE_TRACKING = OFF;
    PRINT 'Disabled change tracking on database';
END
ELSE
    PRINT 'Change tracking already disabled on database';
