import { timingSafeEqual } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";

export const PIPELINE_KILL_SWITCH_KEY_ENV = "PIPELINE_KILL_SWITCH_KEY";
export const PIPELINE_KILL_SWITCH_KEY_HEADER = "x-pipeline-kill-switch-key";
export const PIPELINE_KILL_SWITCH_SOURCE_HEADER = "x-pipeline-kill-switch-source";

function safeEquals(left: string, right: string): boolean {
  const leftBuffer = Buffer.from(left);
  const rightBuffer = Buffer.from(right);

  if (leftBuffer.length !== rightBuffer.length) {
    return false;
  }

  return timingSafeEqual(leftBuffer, rightBuffer);
}

export function requirePipelineKillSwitchKey(request: NextRequest): NextResponse | null {
  const expected = process.env[PIPELINE_KILL_SWITCH_KEY_ENV]?.trim();
  if (!expected) {
    return NextResponse.json(
      { error: `${PIPELINE_KILL_SWITCH_KEY_ENV} is not configured.` },
      { status: 503 }
    );
  }

  const provided = request.headers.get(PIPELINE_KILL_SWITCH_KEY_HEADER)?.trim();
  if (!provided) {
    return NextResponse.json(
      { error: `${PIPELINE_KILL_SWITCH_KEY_HEADER} header is required.` },
      { status: 401 }
    );
  }

  if (!safeEquals(provided, expected)) {
    return NextResponse.json(
      { error: "Invalid kill switch key." },
      { status: 403 }
    );
  }

  return null;
}

export function getPipelineKillSwitchSource(request: NextRequest, fallback: string): string {
  const header = request.headers.get(PIPELINE_KILL_SWITCH_SOURCE_HEADER)?.trim();
  if (!header) {
    return fallback;
  }

  return header.replace(/[^a-zA-Z0-9._:-]/g, "_").slice(0, 200) || fallback;
}
