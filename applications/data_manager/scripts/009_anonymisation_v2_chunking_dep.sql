-- ============================================================================
-- Migration 009: Ensure chunking is a SOFT dependency for anonymisation
-- ============================================================================
-- Anonymisation v2 prefers chunking output but can fall back to raw extracted
-- text. Keeping the dependency soft means:
--   - If a rule activates both chunking + anonymisation → anonymisation waits
--   - If a rule activates only extraction + anonymisation → proceeds without chunks
-- ============================================================================

UPDATE pipeline_step_dependencies
SET is_hard = 0
WHERE step_id = 'anonymisation' AND depends_on = 'chunking';
