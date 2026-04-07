-- Migration 021: Fix pattern_used truncation + drop unnecessary view
-- 2026-02-25
--
-- Bug: chunking_outputs.pattern_used is NVARCHAR(200) — too short for
--      LLM-generated regex patterns on NDA-style documents with many
--      section headings.  Widen to NVARCHAR(MAX).
--
-- Fix: The DATETIMEOFFSET read issue (ODBC type -155) is fixed in the
--      indexing_worker Python code via pyodbc output converter.  Drop the
--      v_document_metadata_safe view that was created prematurely.
-- ────────────────────────────────────────────────────────────────────────

-- 1. Widen pattern_used
ALTER TABLE chunking_outputs
    ALTER COLUMN pattern_used NVARCHAR(MAX) NULL;
GO

-- 2. Drop the view — no longer needed (fix is in Python code)
IF OBJECT_ID('dbo.v_document_metadata_safe', 'V') IS NOT NULL
    DROP VIEW dbo.v_document_metadata_safe;
GO
