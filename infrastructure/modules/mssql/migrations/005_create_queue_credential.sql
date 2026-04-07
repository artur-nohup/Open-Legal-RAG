-- 005_create_queue_credential.sql
-- Database-scoped credential for SQL Server managed identity auth to Storage Queue
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 005_create_queue_credential.sql
--
-- Prerequisites:
--   1. SQL Server must have a system-assigned managed identity (Terraform: identity { type = "SystemAssigned" })
--   2. The managed identity must have "Storage Queue Data Contributor" on the storage account (Terraform RBAC)

-- Master key is required for database-scoped credentials
IF NOT EXISTS (SELECT * FROM sys.symmetric_keys WHERE name = '##MS_DatabaseMasterKey##')
BEGIN
    CREATE MASTER KEY ENCRYPTION BY PASSWORD = 'ChangeMeAfterCreation!1';
    PRINT 'Created database master key';
END;

-- Credential for managed identity auth to Azure Storage Queue
IF NOT EXISTS (SELECT * FROM sys.database_scoped_credentials WHERE name = 'https://REDACTED.queue.core.windows.net')
BEGIN
    CREATE DATABASE SCOPED CREDENTIAL [https://REDACTED.queue.core.windows.net]
    WITH IDENTITY = 'Managed Identity',
         SECRET = '{"resourceid": "https://storage.azure.com/"}';
    PRINT 'Created database-scoped credential for Storage Queue';
END;

-- Grant permissions to REDACTED for using the credential and external endpoints
GRANT REFERENCES ON DATABASE SCOPED CREDENTIAL::[https://REDACTED.queue.core.windows.net] TO [REDACTED];
GRANT EXECUTE ANY EXTERNAL ENDPOINT TO [REDACTED];
PRINT 'Granted REFERENCES and EXECUTE ANY EXTERNAL ENDPOINT to REDACTED';
