-- 001_create_document_metadata.sql
-- Initial schema for DocumentMetadata (migrated from Azure Table Storage)
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 001_create_document_metadata.sql

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_metadata')
BEGIN
    CREATE TABLE document_metadata (
        -- Azure Table system properties
        partition_key     NVARCHAR(500) NOT NULL,
        row_key           NVARCHAR(500) NOT NULL,
        [timestamp]       DATETIMEOFFSET,

        -- Document identification
        content_id        NVARCHAR(500),
        doc_version       NVARCHAR(500),
        document_class    NVARCHAR(500),
        title             NVARCHAR(MAX),

        -- File properties
        blob_name         NVARCHAR(MAX),
        blob_url          NVARCHAR(MAX),
        filename          NVARCHAR(500),
        extension         NVARCHAR(100),
        file_size         NVARCHAR(100),
        full_path         NVARCHAR(MAX),

        -- Dossier / tray hierarchy
        dossier_id        NVARCHAR(500),
        dossier_name      NVARCHAR(MAX),
        dossier_reference NVARCHAR(500),
        tray_id           NVARCHAR(500),
        tray_name         NVARCHAR(MAX),
        tray_number       NVARCHAR(500),
        container_id      NVARCHAR(500),
        category          NVARCHAR(500),

        -- Audit
        create_date       NVARCHAR(500),
        create_user       NVARCHAR(500),
        modify_date       NVARCHAR(500),
        uploaded_at       NVARCHAR(500),

        CONSTRAINT PK_document_metadata PRIMARY KEY (row_key)
    );
END;

-- Indexes for common query patterns
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_partition_key')
    CREATE INDEX idx_document_metadata_partition_key ON document_metadata (partition_key);

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_filename')
    CREATE INDEX idx_document_metadata_filename ON document_metadata (filename);

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_dossier_id')
    CREATE INDEX idx_document_metadata_dossier_id ON document_metadata (dossier_id);

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_category')
    CREATE INDEX idx_document_metadata_category ON document_metadata (category);

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_document_class')
    CREATE INDEX idx_document_metadata_document_class ON document_metadata (document_class);
