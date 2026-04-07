/*
 * Migration 036 — Search Exclusions And Problem Documents
 *
 * Adds:
 * - document_search_exclusions: authoritative search-only exclusions for
 *   whole documents or individual chunks/clauses.
 * - document_system_state summary columns so problematic documents are easy
 *   to query without re-aggregating exclusions every time.
 */

PRINT '=== Migration 036: search exclusions and problem document state ===';
GO

IF OBJECT_ID('document_system_state', 'U') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'is_problematic'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD is_problematic BIT NOT NULL
                CONSTRAINT DF_document_system_state_is_problematic DEFAULT 0;
        PRINT 'Added document_system_state.is_problematic';
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'search_visibility_status'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD search_visibility_status NVARCHAR(24) NOT NULL
                CONSTRAINT DF_document_system_state_search_visibility_status DEFAULT 'visible';
        PRINT 'Added document_system_state.search_visibility_status';
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'problematic_reason_kind'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD problematic_reason_kind NVARCHAR(40) NULL;
        PRINT 'Added document_system_state.problematic_reason_kind';
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'excluded_chunk_count'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD excluded_chunk_count INT NOT NULL
                CONSTRAINT DF_document_system_state_excluded_chunk_count DEFAULT 0;
        PRINT 'Added document_system_state.excluded_chunk_count';
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'problematic_updated_at'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD problematic_updated_at DATETIMEOFFSET NULL;
        PRINT 'Added document_system_state.problematic_updated_at';
    END
END
ELSE
    PRINT 'Skipping document_system_state changes: table does not exist';
GO

IF OBJECT_ID('document_system_state', 'U') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID('document_system_state')
          AND name = 'CK_document_system_state_search_visibility_status'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD CONSTRAINT CK_document_system_state_search_visibility_status
            CHECK (search_visibility_status IN ('visible', 'partially_excluded', 'excluded'));
        PRINT 'Added CK_document_system_state_search_visibility_status';
    END

    IF NOT EXISTS (
        SELECT 1
        FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID('document_system_state')
          AND name = 'CK_document_system_state_problematic_reason_kind'
    )
    BEGIN
        ALTER TABLE document_system_state
            ADD CONSTRAINT CK_document_system_state_problematic_reason_kind
            CHECK (
                problematic_reason_kind IS NULL
                OR problematic_reason_kind IN ('low_quality', 'irrelevant')
            );
        PRINT 'Added CK_document_system_state_problematic_reason_kind';
    END
END
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NULL
BEGIN
    CREATE TABLE document_search_exclusions (
        exclusion_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        row_key NVARCHAR(100) NOT NULL,
        exclusion_scope NVARCHAR(20) NOT NULL,
        chunk_index INT NULL,
        hierarchy_path_snapshot NVARCHAR(1000) NULL,
        reason_kind NVARCHAR(40) NOT NULL,
        reason NVARCHAR(MAX) NOT NULL,
        source NVARCHAR(20) NOT NULL
            CONSTRAINT DF_document_search_exclusions_source DEFAULT 'user',
        query_text NVARCHAR(4000) NULL,
        source_index NVARCHAR(255) NOT NULL,
        metadata_json NVARCHAR(MAX) NULL,
        active BIT NOT NULL
            CONSTRAINT DF_document_search_exclusions_active DEFAULT 1,
        search_delete_status NVARCHAR(20) NOT NULL
            CONSTRAINT DF_document_search_exclusions_search_delete_status DEFAULT 'pending',
        search_delete_error NVARCHAR(MAX) NULL,
        created_at DATETIMEOFFSET NOT NULL
            CONSTRAINT DF_document_search_exclusions_created_at DEFAULT SYSDATETIMEOFFSET(),
        updated_at DATETIMEOFFSET NOT NULL
            CONSTRAINT DF_document_search_exclusions_updated_at DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT CK_document_search_exclusions_scope
            CHECK (exclusion_scope IN ('document', 'chunk')),
        CONSTRAINT CK_document_search_exclusions_reason_kind
            CHECK (reason_kind IN ('low_quality', 'irrelevant')),
        CONSTRAINT CK_document_search_exclusions_source
            CHECK (source IN ('user', 'model')),
        CONSTRAINT CK_document_search_exclusions_active
            CHECK (active IN (0, 1)),
        CONSTRAINT CK_document_search_exclusions_search_delete_status
            CHECK (search_delete_status IN ('pending', 'deleted', 'failed')),
        CONSTRAINT CK_document_search_exclusions_metadata_json
            CHECK (metadata_json IS NULL OR ISJSON(metadata_json) = 1),
        CONSTRAINT CK_document_search_exclusions_chunk_scope
            CHECK (
                (exclusion_scope = 'document' AND chunk_index IS NULL)
                OR (exclusion_scope = 'chunk' AND chunk_index IS NOT NULL)
            )
    );
    PRINT 'Created table document_search_exclusions';
END
ELSE
    PRINT 'Table document_search_exclusions already exists';
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
   AND EXISTS (
        SELECT 1
        FROM sys.columns
        WHERE object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'source_index'
          AND is_nullable = 1
   )
BEGIN
    IF EXISTS (
        SELECT 1
        FROM document_search_exclusions
        WHERE source_index IS NULL OR LTRIM(RTRIM(source_index)) = ''
    )
        PRINT 'Skipping source_index NOT NULL upgrade: existing exclusions have no source_index';
    ELSE
    BEGIN
        ALTER TABLE document_search_exclusions
            ALTER COLUMN source_index NVARCHAR(255) NOT NULL;
        PRINT 'Updated document_search_exclusions.source_index to NOT NULL';
    END
END
GO

DECLARE @document_metadata_target SYSNAME =
    CASE
        WHEN OBJECT_ID('document_metadata_all', 'U') IS NOT NULL THEN 'document_metadata_all'
        WHEN OBJECT_ID('document_metadata', 'U') IS NOT NULL THEN 'document_metadata'
        ELSE NULL
    END;

IF @document_metadata_target IS NOT NULL
   AND OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
   AND NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE parent_object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'FK_document_search_exclusions_document_metadata'
   )
BEGIN
    DECLARE @fk_sql NVARCHAR(MAX) =
        N'ALTER TABLE document_search_exclusions ADD CONSTRAINT FK_document_search_exclusions_document_metadata ' +
        N'FOREIGN KEY (row_key) REFERENCES ' + QUOTENAME(@document_metadata_target) + N'(row_key) ON DELETE CASCADE;';
    EXEC sp_executesql @fk_sql;
    PRINT 'Added FK_document_search_exclusions_document_metadata';
END
ELSE IF @document_metadata_target IS NULL
    PRINT 'Skipping FK_document_search_exclusions_document_metadata: no base document_metadata table found';
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
BEGIN
    IF EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'idx_document_search_exclusions_row_key'
    )
        DROP INDEX idx_document_search_exclusions_row_key ON document_search_exclusions;

    CREATE NONCLUSTERED INDEX idx_document_search_exclusions_row_key
        ON document_search_exclusions (row_key, source_index, active, exclusion_scope, updated_at DESC);
    PRINT 'Created idx_document_search_exclusions_row_key';
END
ELSE
    PRINT 'Skipping idx_document_search_exclusions_row_key: table does not exist';
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
BEGIN
    IF EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'idx_document_search_exclusions_chunk'
    )
        DROP INDEX idx_document_search_exclusions_chunk ON document_search_exclusions;

    CREATE NONCLUSTERED INDEX idx_document_search_exclusions_chunk
        ON document_search_exclusions (row_key, source_index, chunk_index, active)
        WHERE exclusion_scope = 'chunk'
          AND source_index IS NOT NULL;
    PRINT 'Created idx_document_search_exclusions_chunk';
END
ELSE
    PRINT 'Skipping idx_document_search_exclusions_chunk: table does not exist';
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
BEGIN
    IF EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'ux_document_search_exclusions_active_document'
    )
        DROP INDEX ux_document_search_exclusions_active_document ON document_search_exclusions;

    CREATE UNIQUE NONCLUSTERED INDEX ux_document_search_exclusions_active_document
        ON document_search_exclusions (row_key, source_index)
        WHERE active = 1
          AND exclusion_scope = 'document'
          AND source_index IS NOT NULL;
    PRINT 'Created ux_document_search_exclusions_active_document';
END
ELSE
    PRINT 'Skipping ux_document_search_exclusions_active_document: table does not exist';
GO

IF OBJECT_ID('document_search_exclusions', 'U') IS NOT NULL
BEGIN
    IF EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('document_search_exclusions')
          AND name = 'ux_document_search_exclusions_active_chunk'
    )
        DROP INDEX ux_document_search_exclusions_active_chunk ON document_search_exclusions;

    CREATE UNIQUE NONCLUSTERED INDEX ux_document_search_exclusions_active_chunk
        ON document_search_exclusions (row_key, source_index, chunk_index)
        WHERE active = 1
          AND exclusion_scope = 'chunk'
          AND source_index IS NOT NULL;
    PRINT 'Created ux_document_search_exclusions_active_chunk';
END
ELSE
    PRINT 'Skipping ux_document_search_exclusions_active_chunk: table does not exist';
GO

IF OBJECT_ID('document_system_state', 'U') IS NOT NULL
   AND NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('document_system_state')
          AND name = 'idx_document_system_state_problematic'
   )
BEGIN
    CREATE NONCLUSTERED INDEX idx_document_system_state_problematic
        ON document_system_state (is_problematic, search_visibility_status)
        INCLUDE (problematic_reason_kind, excluded_chunk_count, problematic_updated_at);
    PRINT 'Created idx_document_system_state_problematic';
END
ELSE
    PRINT 'Index idx_document_system_state_problematic already exists or document_system_state missing';
GO

PRINT '=== Migration 036 complete: search exclusions and problem document state ===';
GO
