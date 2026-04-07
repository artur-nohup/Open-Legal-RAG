import { NextRequest, NextResponse } from "next/server";
import {
  deleteAgentKnowledge,
  getAgentKnowledge,
  updateAgentKnowledge,
} from "@/lib/agent-knowledge-queries";
import { AGENT_KNOWLEDGE_KINDS, type AgentKnowledgeKind } from "@/lib/types";

function parseKind(value: string): AgentKnowledgeKind | null {
  return (AGENT_KNOWLEDGE_KINDS as readonly string[]).includes(value)
    ? (value as AgentKnowledgeKind)
    : null;
}

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ kind: string; id: string }> }
) {
  try {
    const { kind: rawKind, id: rawId } = await params;
    const kind = parseKind(rawKind);
    const id = Number(rawId);
    if (!kind || !Number.isInteger(id) || id < 1) {
      return NextResponse.json({ error: "Invalid kind or id" }, { status: 400 });
    }

    const entry = await getAgentKnowledge(kind, id);
    if (!entry) {
      return NextResponse.json({ error: "Entry not found" }, { status: 404 });
    }

    return NextResponse.json(entry);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ kind: string; id: string }> }
) {
  try {
    const { kind: rawKind, id: rawId } = await params;
    const kind = parseKind(rawKind);
    const id = Number(rawId);
    if (!kind || !Number.isInteger(id) || id < 1) {
      return NextResponse.json({ error: "Invalid kind or id" }, { status: 400 });
    }

    const body = await request.json();
    const entry = await updateAgentKnowledge(kind, id, {
      title: typeof body.title === "string" ? body.title : undefined,
      body: typeof body.body === "string" ? body.body : undefined,
      problem: typeof body.problem === "string" ? body.problem : undefined,
      suggestion: typeof body.suggestion === "string" ? body.suggestion : undefined,
      rule_id:
        typeof body.rule_id === "string" || body.rule_id === null ? body.rule_id : undefined,
      status: typeof body.status === "string" ? body.status : undefined,
    });

    if (!entry) {
      return NextResponse.json({ error: "Entry not found" }, { status: 404 });
    }

    return NextResponse.json(entry);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function DELETE(
  _request: NextRequest,
  { params }: { params: Promise<{ kind: string; id: string }> }
) {
  try {
    const { kind: rawKind, id: rawId } = await params;
    const kind = parseKind(rawKind);
    const id = Number(rawId);
    if (!kind || !Number.isInteger(id) || id < 1) {
      return NextResponse.json({ error: "Invalid kind or id" }, { status: 400 });
    }

    const deleted = await deleteAgentKnowledge(kind, id);
    if (!deleted) {
      return NextResponse.json({ error: "Entry not found" }, { status: 404 });
    }

    return NextResponse.json({ deleted: true });
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}
