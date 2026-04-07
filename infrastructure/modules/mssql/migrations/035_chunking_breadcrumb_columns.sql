/*
 * Migration 035 — Chunking Breadcrumb Columns
 *
 * Adds pre-computed breadcrumb and heading_line_count columns to
 * chunking_outputs so that the indexing worker can use them directly
 * instead of walking the chunk hierarchy at index time.
 *
 * - breadcrumb: JSON array of heading strings (NVARCHAR(MAX))
 * - heading_line_count: number of lines consumed by the heading (INT, default 0)
 *
 * Old data without these columns continues to work via the existing
 * .h-based hierarchy walk fallback in the indexing worker.
 */

-- Step 1: Add breadcrumb column (nullable — old data will be NULL)
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('chunking_outputs')
      AND name = 'breadcrumb'
)
BEGIN
    ALTER TABLE chunking_outputs ADD breadcrumb NVARCHAR(MAX) NULL;
    PRINT 'Added breadcrumb column to chunking_outputs';
END
ELSE
    PRINT 'Column breadcrumb already exists on chunking_outputs';
GO

-- Step 2: Add heading_line_count column (default 0 for backward compat)
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('chunking_outputs')
      AND name = 'heading_line_count'
)
BEGIN
    ALTER TABLE chunking_outputs ADD heading_line_count INT NOT NULL DEFAULT 0;
    PRINT 'Added heading_line_count column to chunking_outputs';
END
ELSE
    PRINT 'Column heading_line_count already exists on chunking_outputs';
GO

PRINT '=== Migration 035 complete: Chunking breadcrumb columns ===';
GO
