import { Client } from "@elastic/elasticsearch";

let client: Client | null = null;

export function getEsClient(): Client {
  if (client) return client;

  const url = process.env.ELASTICSEARCH_URL;
  const username = process.env.ELASTICSEARCH_USERNAME;
  const password = process.env.ELASTICSEARCH_PASSWORD;

  if (!url) {
    throw new Error("ELASTICSEARCH_URL is not set");
  }

  client = new Client({
    node: url,
    auth:
      username && password ? { username, password } : undefined,
  });

  return client;
}
