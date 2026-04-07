-- Migration 039: Pipeline kill switch control table
--
-- Adds a singleton control row used by the index manager kill switch.
-- The table is intentionally small and generic: it only tracks whether
-- pipeline-mutating operations are currently halted, plus operator context.

PRINT '=== Migration 039: pipeline kill switch control table ===';
GO

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'pipeline_control')
BEGIN
    CREATE TABLE pipeline_control (
        control_id   INT            NOT NULL
            CONSTRAINT PK_pipeline_control PRIMARY KEY
            CONSTRAINT CK_pipeline_control_singleton CHECK (control_id = 1),
        is_halted    BIT            NOT NULL
            CONSTRAINT DF_pipeline_control_is_halted DEFAULT 0,
        halt_reason  NVARCHAR(500)  NULL,
        halted_by    NVARCHAR(200)  NULL,
        halted_at    DATETIMEOFFSET NULL,
        updated_at   DATETIMEOFFSET NOT NULL
            CONSTRAINT DF_pipeline_control_updated_at DEFAULT SYSDATETIMEOFFSET()
    );

    PRINT 'Created table pipeline_control';
END
ELSE
    PRINT 'Table pipeline_control already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_control')
      AND name = 'halt_reason'
)
BEGIN
    ALTER TABLE pipeline_control ADD halt_reason NVARCHAR(500) NULL;
    PRINT 'Added column pipeline_control.halt_reason';
END
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_control')
      AND name = 'halted_by'
)
BEGIN
    ALTER TABLE pipeline_control ADD halted_by NVARCHAR(200) NULL;
    PRINT 'Added column pipeline_control.halted_by';
END
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_control')
      AND name = 'halted_at'
)
BEGIN
    ALTER TABLE pipeline_control ADD halted_at DATETIMEOFFSET NULL;
    PRINT 'Added column pipeline_control.halted_at';
END
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_control')
      AND name = 'updated_at'
)
BEGIN
    ALTER TABLE pipeline_control
    ADD updated_at DATETIMEOFFSET NOT NULL
        CONSTRAINT DF_pipeline_control_updated_at_backfill DEFAULT SYSDATETIMEOFFSET();
    PRINT 'Added column pipeline_control.updated_at';
END
GO

IF NOT EXISTS (SELECT 1 FROM pipeline_control WHERE control_id = 1)
BEGIN
    INSERT INTO pipeline_control (control_id, is_halted, updated_at)
    VALUES (1, 0, SYSDATETIMEOFFSET());
    PRINT 'Inserted singleton row into pipeline_control';
END
ELSE
    PRINT 'Singleton row already exists in pipeline_control';
GO

PRINT '=== Migration 039 complete ===';
GO
