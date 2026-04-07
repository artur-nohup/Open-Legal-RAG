-- ============================================================================
-- Migration 008: Register anonymisation pipeline step
-- ============================================================================
-- Adds the anonymisation step to the modular pipeline.
-- Hard dependency on extraction (must complete first).
-- Soft dependency on chunking (if requested, wait for it).
-- Embedding gets a soft dependency on anonymisation (if requested, wait for it).
-- ============================================================================

-- Register the anonymisation step
INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order, is_active)
VALUES ('anonymisation', 'anonymisation-tasks', 'Anonymisation', 45, 1);

-- Hard dep: extraction must complete first
INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard)
VALUES ('anonymisation', 'extraction', 1);

-- Soft dep: if chunking was requested, wait for it
INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard)
VALUES ('anonymisation', 'chunking', 0);

-- Soft dep: embedding waits for anonymisation if it was requested
INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard)
VALUES ('embedding', 'anonymisation', 0);
