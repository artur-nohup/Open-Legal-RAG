-- 009_add_blob_url_hash.sql
-- Add a persisted computed column for hash-based blob_url lookups.
-- blob_url is NVARCHAR(MAX) and cannot be indexed directly. The hash
-- enables fast lookups for the metadata-lookup skill which receives
-- metadata_storage_path (blob URL) and needs to find the SQL row.
--
-- Lookup pattern: WHERE blob_url_hash = HASHBYTES('SHA2_256', LOWER(LTRIM(RTRIM(@blob_url)))) AND blob_url = @blob_url
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 009_add_blob_url_hash.sql

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'blob_url_hash'
)
BEGIN
    ALTER TABLE document_metadata
    ADD blob_url_hash AS CAST(HASHBYTES('SHA2_256', LOWER(LTRIM(RTRIM(blob_url)))) AS BINARY(32)) PERSISTED;
    PRINT 'Added computed column blob_url_hash to document_metadata';
END
ELSE
    PRINT 'Column blob_url_hash already exists on document_metadata';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_blob_url_hash'
)
BEGIN
    CREATE INDEX idx_document_metadata_blob_url_hash ON document_metadata (blob_url_hash);
    PRINT 'Created index idx_document_metadata_blob_url_hash';
END
ELSE
    PRINT 'Index idx_document_metadata_blob_url_hash already exists';
