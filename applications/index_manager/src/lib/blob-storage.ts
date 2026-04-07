import { BlobServiceClient } from "@azure/storage-blob";
import { DefaultAzureCredential } from "@azure/identity";

let client: BlobServiceClient | null = null;

function getBlobServiceClient(): BlobServiceClient {
  if (client) return client;

  const connStr = process.env.BLOB_STORAGE_CONNECTION_STRING;
  if (connStr) {
    client = BlobServiceClient.fromConnectionString(connStr);
  } else {
    const accountUrl =
      process.env.BLOB_STORAGE_ACCOUNT_URL ||
      "https://REDACTED.blob.core.windows.net";
    client = new BlobServiceClient(accountUrl, new DefaultAzureCredential());
  }

  return client;
}

export async function checkBlobMetadata(
  blobUrl: string
): Promise<{ exists: boolean; indxDelete: string | null }> {
  const url = new URL(blobUrl);
  // URL format: https://<account>.blob.core.windows.net/<container>/<blob-path>
  const pathParts = url.pathname.split("/").filter(Boolean);
  const containerName = pathParts[0];
  const blobPath = pathParts.slice(1).join("/");

  const svc = getBlobServiceClient();
  const containerClient = svc.getContainerClient(containerName);
  const blobClient = containerClient.getBlobClient(blobPath);

  try {
    const props = await blobClient.getProperties();
    const indxDelete = props.metadata?.indx_delete ?? null;
    return { exists: true, indxDelete };
  } catch (e: unknown) {
    if (
      typeof e === "object" &&
      e !== null &&
      "statusCode" in e &&
      (e as { statusCode: number }).statusCode === 404
    ) {
      return { exists: false, indxDelete: null };
    }
    throw e;
  }
}
