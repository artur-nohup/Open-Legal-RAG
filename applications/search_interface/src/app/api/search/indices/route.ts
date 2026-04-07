import { NextResponse } from "next/server";
import { getEsClient } from "@/lib/es-client";

export async function GET() {
  try {
    const client = getEsClient();
    const catResponse = await client.cat.indices({ format: "json" });

    const indices = (catResponse as Array<Record<string, string>>)
      .filter((idx) => !idx.index?.startsWith("."))
      .map((idx) => ({
        name: idx.index ?? "",
        docsCount: parseInt(idx["docs.count"] ?? "0", 10),
        storeSize: idx["store.size"] ?? "0b",
        health: idx.health ?? "unknown",
      }))
      .sort((a, b) => a.name.localeCompare(b.name));

    return NextResponse.json({ indices });
  } catch (err) {
    console.error("Failed to list indices:", err);
    return NextResponse.json(
      { error: "Failed to list indices", details: String(err) },
      { status: 500 }
    );
  }
}
