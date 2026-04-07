-- Migration 014: Register indexing pipeline step
-- Adds the Elasticsearch indexing step (order 50) with dependencies on
-- embedding (hard), field_extraction (soft), and anonymisation (soft).
--
-- Idempotent: skips if the step already exists.

IF NOT EXISTS (SELECT 1 FROM pipeline_steps WHERE step_id = 'indexing')
BEGIN
    INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order, is_active)
    VALUES ('indexing', 'indexing-tasks', 'Indexing', 50, 1);

    INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard) VALUES
      ('indexing', 'embedding',         1),  -- hard: vectors required
      ('indexing', 'field_extraction',  0),  -- soft: wait if requested
      ('indexing', 'anonymisation',     0);  -- soft: use anonymised chunks if available
END
