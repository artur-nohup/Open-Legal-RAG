-- 011_create_extraction_pipeline.sql
-- Add text extraction pipeline schema: extraction_status column on
-- document_metadata + new document_extractions table for storing
-- extracted text separate from the metadata table.
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 011_create_extraction_pipeline.sql

-- Step 1: Add extraction_status column to document_metadata
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'extraction_status'
)
BEGIN
    ALTER TABLE document_metadata
    ADD extraction_status NVARCHAR(20) DEFAULT 'pending';
    PRINT 'Added column extraction_status to document_metadata';
END
ELSE
    PRINT 'Column extraction_status already exists on document_metadata';
GO

-- Index for filtering by extraction status (queue population queries)
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_extraction_status'
)
BEGIN
    CREATE INDEX idx_document_metadata_extraction_status
        ON document_metadata (extraction_status);
    PRINT 'Created index idx_document_metadata_extraction_status';
END
ELSE
    PRINT 'Index idx_document_metadata_extraction_status already exists';
GO

-- Step 2: Create document_extractions table (separate to keep document_metadata lean)
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_extractions')
BEGIN
    CREATE TABLE document_extractions (
        row_key             NVARCHAR(500) PRIMARY KEY,
        extracted_text      NVARCHAR(MAX),
        extraction_meta     NVARCHAR(MAX),    -- Tika metadata JSON
        content_length      INT,              -- character count for quick stats
        extracted_at        DATETIMEOFFSET DEFAULT SYSDATETIMEOFFSET(),
        extractor_version   NVARCHAR(100),    -- e.g. "data-extraction-service:0.3.5.2"
        CONSTRAINT FK_extractions_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table document_extractions';
END
ELSE
    PRINT 'Table document_extractions already exists';
