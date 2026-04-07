-- Migration 038: dedicated search system review store

PRINT '=== Migration 038: search system review store ===';
GO

IF OBJECT_ID('search_system_reviews', 'U') IS NULL
BEGIN
    CREATE TABLE search_system_reviews (
        review_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        title NVARCHAR(200) NOT NULL,
        search_goal NVARCHAR(MAX) NOT NULL,
        outcome NVARCHAR(30) NOT NULL,
        primary_target_index NVARCHAR(255) NULL,
        target_indexes_json NVARCHAR(MAX) NOT NULL
            CONSTRAINT DF_search_system_reviews_target_indexes_json DEFAULT N'[]',
        categories_json NVARCHAR(MAX) NOT NULL,
        summary NVARCHAR(MAX) NOT NULL,
        learnings NVARCHAR(MAX) NULL,
        missing_or_weaknesses NVARCHAR(MAX) NULL,
        suggested_changes NVARCHAR(MAX) NULL,
        remarks NVARCHAR(MAX) NULL,
        metadata_json NVARCHAR(MAX) NULL,
        source NVARCHAR(20) NOT NULL
            CONSTRAINT DF_search_system_reviews_source DEFAULT 'model',
        created_at DATETIMEOFFSET NOT NULL
            CONSTRAINT DF_search_system_reviews_created_at DEFAULT SYSDATETIMEOFFSET(),
        updated_at DATETIMEOFFSET NOT NULL
            CONSTRAINT DF_search_system_reviews_updated_at DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT CK_search_system_reviews_outcome
            CHECK (outcome IN ('found', 'partially_found', 'not_found', 'blocked', 'inconclusive')),
        CONSTRAINT CK_search_system_reviews_target_indexes_json
            CHECK (ISJSON(target_indexes_json) = 1),
        CONSTRAINT CK_search_system_reviews_categories_json
            CHECK (ISJSON(categories_json) = 1),
        CONSTRAINT CK_search_system_reviews_metadata_json
            CHECK (metadata_json IS NULL OR ISJSON(metadata_json) = 1),
        CONSTRAINT CK_search_system_reviews_source
            CHECK (source IN ('user', 'model'))
    );
    PRINT 'Created search_system_reviews';
END
ELSE
    PRINT 'search_system_reviews already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes
    WHERE object_id = OBJECT_ID('search_system_reviews')
      AND name = 'idx_search_system_reviews_outcome_updated'
)
BEGIN
    CREATE INDEX idx_search_system_reviews_outcome_updated
    ON search_system_reviews (outcome, updated_at DESC)
    INCLUDE (primary_target_index, source);
    PRINT 'Created idx_search_system_reviews_outcome_updated';
END
ELSE
    PRINT 'idx_search_system_reviews_outcome_updated already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes
    WHERE object_id = OBJECT_ID('search_system_reviews')
      AND name = 'idx_search_system_reviews_target_index_updated'
)
BEGIN
    CREATE INDEX idx_search_system_reviews_target_index_updated
    ON search_system_reviews (primary_target_index, updated_at DESC)
    INCLUDE (outcome, source);
    PRINT 'Created idx_search_system_reviews_target_index_updated';
END
ELSE
    PRINT 'idx_search_system_reviews_target_index_updated already exists';
GO
