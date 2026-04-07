import { NextRequest, NextResponse } from "next/server";
import {
  createAgentKnowledge,
  listAgentKnowledge,
} from "@/lib/agent-knowledge-queries";
import { AGENT_KNOWLEDGE_KINDS, type AgentKnowledgeKind } from "@/lib/types";

function parseKind(value: string | null): AgentKnowledgeKind | null {
  if (!value) return null;
  return (AGENT_KNOWLEDGE_KINDS as readonly string[]).includes(value)
    ? (value as AgentKnowledgeKind)
    : null;
}

export async function GET(request: NextRequest) {
  try {
    const searchParams = request.nextUrl.searchParams;
    const kind = parseKind(searchParams.get("kind"));
    if (!kind) {
      return NextResponse.json({ error: "kind must be 'memory' or 'suggestion'" }, { status: 400 });
    }

    const entries = await listAgentKnowledge({
      kind,
      search: searchParams.get("search") || undefined,
      rule_id: searchParams.get("rule_id") || undefined,
      status: searchParams.get("status") || undefined,
      limit: searchParams.get("limit") ? parseInt(searchParams.get("limit") || "50", 10) : undefined,
    });

    return NextResponse.json(entries);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const kind = parseKind(typeof body.kind === "string" ? body.kind : null);
    if (!kind) {
      return NextResponse.json({ error: "kind must be 'memory' or 'suggestion'" }, { status: 400 });
    }
    if (!body.title || typeof body.title !== "string") {
      return NextResponse.json({ error: "title is required" }, { status: 400 });
    }
    if (kind === "memory" && (!body.body || typeof body.body !== "string")) {
      return NextResponse.json({ error: "body is required for memory entries" }, { status: 400 });
    }
    if (kind === "suggestion") {
      if (!body.problem || typeof body.problem !== "string") {
        return NextResponse.json({ error: "problem is required for suggestion entries" }, { status: 400 });
      }
      if (!body.suggestion || typeof body.suggestion !== "string") {
        return NextResponse.json({ error: "suggestion is required for suggestion entries" }, { status: 400 });
      }
    }

    const entry = await createAgentKnowledge({
      kind,
      title: body.title,
      body: body.body,
      problem: body.problem,
      suggestion: body.suggestion,
      rule_id: typeof body.rule_id === "string" ? body.rule_id : null,
      status: typeof body.status === "string" ? body.status : undefined,
    });

    return NextResponse.json(entry, { status: 201 });
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}
