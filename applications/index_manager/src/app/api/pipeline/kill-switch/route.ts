import { NextRequest, NextResponse } from "next/server";
import {
  executePipelineKillSwitch,
  previewPipelineKillSwitch,
  releasePipelineKillSwitchState,
  KillSwitchConfirmationError,
} from "@/lib/pipeline-kill-switch";
import {
  getPipelineKillSwitchSource,
  requirePipelineKillSwitchKey,
} from "@/lib/pipeline-kill-switch-auth";

export const maxDuration = 300;

export async function GET(request: NextRequest) {
  const authError = requirePipelineKillSwitchKey(request);
  if (authError) {
    return authError;
  }

  try {
    const preview = await previewPipelineKillSwitch();
    return NextResponse.json(preview);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  const authError = requirePipelineKillSwitchKey(request);
  if (authError) {
    return authError;
  }

  try {
    const body = await request.json();
    const reason = typeof body.reason === "string" ? body.reason.trim() : "";
    const confirmation =
      typeof body.confirmation === "string" ? body.confirmation.trim() : "";

    if (!reason) {
      return NextResponse.json(
        { error: "reason is required" },
        { status: 400 }
      );
    }

    if (!confirmation) {
      return NextResponse.json(
        { error: "confirmation is required" },
        { status: 400 }
      );
    }

    const result = await executePipelineKillSwitch({
      reason,
      confirmation,
      requestedBy: getPipelineKillSwitchSource(request, "index_manager_api"),
    });

    return NextResponse.json(result);
  } catch (error) {
    if (error instanceof KillSwitchConfirmationError) {
      return NextResponse.json(
        {
          error: error.message,
          preview: error.preview,
        },
        { status: 409 }
      );
    }

    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function DELETE(request: NextRequest) {
  const authError = requirePipelineKillSwitchKey(request);
  if (authError) {
    return authError;
  }

  try {
    const result = await releasePipelineKillSwitchState({
      requestedBy: getPipelineKillSwitchSource(request, "index_manager_api"),
    });

    return NextResponse.json({
      control: result,
      note: "Kill switch released. Worker container apps remain stopped and must be started separately.",
    });
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}
