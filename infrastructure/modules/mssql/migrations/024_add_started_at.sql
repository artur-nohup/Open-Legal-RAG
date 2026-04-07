-- 024: Add started_at to document_step_state for per-step timing tracking
-- Records when a worker begins processing, enabling:
--   queue wait time  = started_at - queued_at
--   processing time  = completed_at - started_at

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_step_state') AND name = 'started_at'
)
BEGIN
    ALTER TABLE document_step_state ADD started_at DATETIMEOFFSET NULL;
    PRINT 'Added column started_at to document_step_state';
END
ELSE
    PRINT 'Column started_at already exists on document_step_state';
GO
