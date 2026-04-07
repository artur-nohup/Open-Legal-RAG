-- 008_create_search_field_registry.sql
-- Single source of truth for metadata fields in the Azure AI Search index.
-- Used by the metadata-lookup skill and push API to know which SQL columns
-- to read and how to configure index fields.
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 008_create_search_field_registry.sql

IF OBJECT_ID('search_field_registry', 'U') IS NULL
BEGIN
    CREATE TABLE search_field_registry (
        field_name   NVARCHAR(100)  NOT NULL PRIMARY KEY,  -- index field name
        sql_column   NVARCHAR(128)  NOT NULL,              -- column in document_metadata
        field_type   NVARCHAR(50)   NOT NULL DEFAULT 'Edm.String',
        searchable   BIT NOT NULL DEFAULT 0,
        filterable   BIT NOT NULL DEFAULT 0,
        facetable    BIT NOT NULL DEFAULT 0,
        sortable     BIT NOT NULL DEFAULT 0,
        analyzer     NVARCHAR(100)  NULL,     -- e.g. 'de.microsoft', 'keyword', null=standard
        is_active    BIT NOT NULL DEFAULT 1,
        created_at   DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        updated_at   DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
    );
    PRINT 'Created table search_field_registry';
END
ELSE
    PRINT 'Table search_field_registry already exists';

-- Seed with current fields matching var.metadata_fields in Terraform
MERGE search_field_registry AS target
USING (VALUES
    ('title',              'title',              'Edm.String', 1, 1, 0, 0, NULL),
    ('document_class',     'document_class',     'Edm.String', 1, 1, 1, 0, NULL),
    ('category',           'category',           'Edm.String', 1, 1, 1, 0, NULL),
    ('dossier_name',       'dossier_name',       'Edm.String', 1, 1, 1, 0, NULL),
    ('dossier_id',         'dossier_id',         'Edm.String', 0, 1, 0, 0, NULL),
    ('dossier_reference',  'dossier_reference',  'Edm.String', 0, 1, 0, 0, NULL),
    ('extension',          'extension',          'Edm.String', 0, 1, 1, 0, NULL),
    ('filename',           'filename',           'Edm.String', 1, 1, 0, 0, NULL),
    ('create_date',        'create_date',        'Edm.String', 0, 1, 0, 0, NULL),
    ('modify_date',        'modify_date',        'Edm.String', 0, 1, 0, 0, NULL)
) AS source (field_name, sql_column, field_type, searchable, filterable, facetable, sortable, analyzer)
ON target.field_name = source.field_name
WHEN NOT MATCHED THEN
    INSERT (field_name, sql_column, field_type, searchable, filterable, facetable, sortable, analyzer)
    VALUES (source.field_name, source.sql_column, source.field_type, source.searchable, source.filterable, source.facetable, source.sortable, source.analyzer);

PRINT 'Seeded search_field_registry with 10 field definitions';
