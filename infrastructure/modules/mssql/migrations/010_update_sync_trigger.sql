-- 010_update_sync_trigger.sql
-- Expand the sync trigger to track all metadata columns that appear in the
-- search index. Previously missing: dossier_id, filename, create_date, modify_date.
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 010_update_sync_trigger.sql
--
-- Prerequisites:
--   1. sync_queue table (004)
--   2. Database-scoped credential (005)

CREATE OR ALTER TRIGGER trg_document_metadata_sync
ON document_metadata
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    -- Determine affected rows:
    -- INSERT: all inserted rows (no matching row in deleted)
    -- UPDATE: only rows where sync-relevant columns changed
    -- DELETE: all deleted rows (no matching row in inserted)
    DECLARE @affected TABLE (row_key NVARCHAR(500), blob_url NVARCHAR(MAX) NULL);

    -- Inserts: rows in inserted that have no match in deleted
    INSERT INTO @affected (row_key)
    SELECT i.row_key
    FROM inserted i
    LEFT JOIN deleted d ON i.row_key = d.row_key
    WHERE d.row_key IS NULL;

    -- Updates: rows where sync-relevant columns changed
    -- Now tracks all 11 columns: index_status + 10 metadata fields
    INSERT INTO @affected (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE ISNULL(i.index_status, '') <> ISNULL(d.index_status, '')
       OR ISNULL(i.title, '') <> ISNULL(CAST(d.title AS NVARCHAR(MAX)), '')
       OR ISNULL(i.document_class, '') <> ISNULL(d.document_class, '')
       OR ISNULL(i.category, '') <> ISNULL(d.category, '')
       OR ISNULL(i.dossier_name, '') <> ISNULL(CAST(d.dossier_name AS NVARCHAR(MAX)), '')
       OR ISNULL(i.dossier_reference, '') <> ISNULL(d.dossier_reference, '')
       OR ISNULL(i.extension, '') <> ISNULL(d.extension, '')
       OR ISNULL(i.dossier_id, '') <> ISNULL(d.dossier_id, '')
       OR ISNULL(i.filename, '') <> ISNULL(CAST(d.filename AS NVARCHAR(MAX)), '')
       OR ISNULL(i.create_date, '') <> ISNULL(d.create_date, '')
       OR ISNULL(i.modify_date, '') <> ISNULL(d.modify_date, '');

    -- Deletes: rows in deleted that have no match in inserted
    -- Capture blob_url since the row will no longer exist in document_metadata
    INSERT INTO @affected (row_key, blob_url)
    SELECT d.row_key, CAST(d.blob_url AS NVARCHAR(MAX))
    FROM deleted d
    LEFT JOIN inserted i ON d.row_key = i.row_key
    WHERE i.row_key IS NULL;

    -- Early exit if nothing relevant changed
    IF NOT EXISTS (SELECT 1 FROM @affected)
        RETURN;

    -- Queue affected row_keys for processing
    INSERT INTO sync_queue (row_key, blob_url)
    SELECT row_key, blob_url FROM @affected;

    -- Best-effort HTTP notification to wake up the Function App.
    -- Uses the anonymous HTTP trigger (sp_invoke_external_rest_endpoint
    -- only supports JSON payloads, so Storage Queue XML API won't work).
    BEGIN TRY
        DECLARE @response NVARCHAR(MAX);
        DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/sync-notify';
        DECLARE @payload NVARCHAR(MAX) = N'{"source":"sql_trigger"}';

        EXEC sp_invoke_external_rest_endpoint
            @url = @url,
            @method = 'POST',
            @payload = @payload,
            @timeout = 2,
            @response = @response OUTPUT;
    END TRY
    BEGIN CATCH
        -- Silently swallow errors -- sync_queue entry is the durable record.
        -- Daily RetrySyncFailures timer or manual re-trigger will catch up.
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Updated trigger trg_document_metadata_sync — now tracks dossier_id, filename, create_date, modify_date';
