import { AzureOpenAI } from "openai";

let azureClient: AzureOpenAI | null = null;

function getClient(): AzureOpenAI {
  if (azureClient) return azureClient;

  const endpoint = process.env.AZURE_OPENAI_ENDPOINT;
  const apiKey = process.env.AZURE_OPENAI_API_KEY || process.env.OPENAI_API_KEY;

  if (!endpoint || !apiKey) {
    throw new Error(
      "AZURE_OPENAI_ENDPOINT and either AZURE_OPENAI_API_KEY or OPENAI_API_KEY must be set for semantic search"
    );
  }

  azureClient = new AzureOpenAI({
    endpoint,
    apiKey,
    apiVersion: "2024-10-21",
  });

  return azureClient;
}

export async function embedQuery(text: string): Promise<number[]> {
  const model = process.env.EMBEDDING_MODEL ?? "text-embedding-3-small";
  const client = getClient();

  const response = await client.embeddings.create({
    model,
    input: text,
  });

  return response.data[0].embedding;
}
