-- Migration 020: Drop legacy Azure AI Search infrastructure
--
-- Azure AI Search is no longer used. The modular pipeline (migrations 007+)
-- replaced the sync flow, and Elasticsearch replaced AI Search as the
-- search backend. All objects below are dead code.
--
-- Dropped:
--   1. trg_document_metadata_sync  (trigger on document_metadata → sync_queue)
--   2. sync_queue                  (staging table for metadata sync)
--   3. sync_failures               (dead-letter table for failed syncs)
--   4. search_field_registry       (AI Search field schema, used by metadata-lookup skill)
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 020_drop_legacy_sync.sql


-- ============================================================================
-- PART 1: Drop trigger
-- ============================================================================

PRINT '=== PART 1: Drop trg_document_metadata_sync ===';
GO

IF EXISTS (SELECT 1 FROM sys.triggers WHERE name = 'trg_document_metadata_sync')
BEGIN
    DROP TRIGGER trg_document_metadata_sync;
    PRINT 'Dropped trigger trg_document_metadata_sync';
END
ELSE
    PRINT 'Trigger trg_document_metadata_sync does not exist (already dropped)';
GO


-- ============================================================================
-- PART 2: Drop sync_queue
-- ============================================================================

PRINT '=== PART 2: Drop sync_queue ===';
GO

IF EXISTS (SELECT 1 FROM sys.tables WHERE name = 'sync_queue')
BEGIN
    DROP TABLE sync_queue;
    PRINT 'Dropped table sync_queue';
END
ELSE
    PRINT 'Table sync_queue does not exist (already dropped)';
GO


-- ============================================================================
-- PART 3: Drop sync_failures
-- ============================================================================

PRINT '=== PART 3: Drop sync_failures ===';
GO

IF EXISTS (SELECT 1 FROM sys.tables WHERE name = 'sync_failures')
BEGIN
    DROP TABLE sync_failures;
    PRINT 'Dropped table sync_failures';
END
ELSE
    PRINT 'Table sync_failures does not exist (already dropped)';
GO


-- ============================================================================
-- PART 4: Drop search_field_registry
-- ============================================================================

PRINT '=== PART 4: Drop search_field_registry ===';
GO

IF EXISTS (SELECT 1 FROM sys.tables WHERE name = 'search_field_registry')
BEGIN
    DROP TABLE search_field_registry;
    PRINT 'Dropped table search_field_registry';
END
ELSE
    PRINT 'Table search_field_registry does not exist (already dropped)';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 020 complete: Legacy Azure AI Search infrastructure dropped ===';
PRINT '';
PRINT 'Dropped objects:';
PRINT '  - trg_document_metadata_sync (trigger on document_metadata)';
PRINT '  - sync_queue (staging table, created in migration 004)';
PRINT '  - sync_failures (dead-letter table, created in migration 003)';
PRINT '  - search_field_registry (AI Search field schema, created in migration 008)';
GO
