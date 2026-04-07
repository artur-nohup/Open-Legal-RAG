-- Migration 034: Schema-wide SELECT for rule_validator
--
-- The explore_data MCP tool runs queries under EXECUTE AS USER = 'rule_validator'.
-- Previously grants were added per-table, meaning every new table required a new
-- migration. This replaces that with a single schema-level grant so rule_validator
-- can SELECT from any current and future table/view in dbo.

PRINT '=== Migration 034: schema-wide SELECT for rule_validator ===';
GO

GRANT SELECT ON SCHEMA::dbo TO rule_validator;
PRINT 'Granted SELECT ON SCHEMA::dbo to rule_validator';
GO

PRINT '=== Migration 034 complete ===';
GO
