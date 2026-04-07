import { NextResponse } from "next/server";
import { getPool } from "@/lib/db";

export async function GET() {
  const checks: Record<string, string> = {};

  try {
    const pool = await getPool();
    await pool.request().query("SELECT 1");
    checks.database = "ok";
  } catch (e) {
    checks.database = `error: ${e instanceof Error ? e.message : String(e)}`;
  }

  const healthy = checks.database === "ok";
  return NextResponse.json(
    { status: healthy ? "healthy" : "unhealthy", checks },
    { status: healthy ? 200 : 503 }
  );
}
