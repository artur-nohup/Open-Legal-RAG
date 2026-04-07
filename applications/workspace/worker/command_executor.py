"""Execute bash commands in the workspace directory."""

import logging
import subprocess
import time

import sentry_sdk

logger = logging.getLogger("ws-worker.executor")

MAX_OUTPUT_SIZE = 1_000_000  # 1MB max output

# First token of the command — enough to identify the tool without leaking args.
def _command_label(command: str) -> str:
    """Return a short label for the command (first token, max 40 chars)."""
    first = command.split()[0] if command.strip() else "empty"
    return first[:40]


def execute_command(command: str, cwd: str, timeout: int = 120) -> dict:
    """Run a bash command and return stdout, stderr, exit_code, duration_ms.

    Commands are executed via bash -c for full shell feature support
    (pipes, redirects, env vars, etc.).
    """
    label = _command_label(command)

    with sentry_sdk.start_span(
        op="command.execute",
        name=f"bash: {label}",
    ) as span:
        span.set_data("command", command[:200])
        span.set_data("timeout", timeout)
        start = time.monotonic()

        try:
            result = subprocess.run(
                ["bash", "-c", command],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )

            duration_ms = int((time.monotonic() - start) * 1000)

            stdout = result.stdout
            stderr = result.stderr

            # Truncate if too large
            if len(stdout) > MAX_OUTPUT_SIZE:
                stdout = stdout[:MAX_OUTPUT_SIZE] + "\n... (output truncated)"
            if len(stderr) > MAX_OUTPUT_SIZE:
                stderr = stderr[:MAX_OUTPUT_SIZE] + "\n... (output truncated)"

            span.set_data("exit_code", result.returncode)
            span.set_data("duration_ms", duration_ms)
            span.set_measurement("command.duration", duration_ms, "millisecond")
            if result.returncode != 0:
                span.set_status("internal_error")

            sentry_sdk.metrics.count(
                "ws.command.executed", 1,
                attributes={"command": label, "success": str(result.returncode == 0)},
            )
            sentry_sdk.metrics.distribution(
                "ws.command.duration", duration_ms, unit="millisecond",
                attributes={"command": label},
            )

            return {
                "stdout": stdout,
                "stderr": stderr,
                "exit_code": result.returncode,
                "duration_ms": duration_ms,
            }

        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - start) * 1000)
            span.set_status("deadline_exceeded")
            span.set_data("exit_code", -1)
            span.set_data("duration_ms", duration_ms)
            span.set_measurement("command.duration", duration_ms, "millisecond")
            sentry_sdk.metrics.count(
                "ws.command.executed", 1,
                attributes={"command": label, "success": "False"},
            )
            sentry_sdk.metrics.distribution(
                "ws.command.duration", duration_ms, unit="millisecond",
                attributes={"command": label},
            )
            return {
                "stdout": "",
                "stderr": f"Command timed out after {timeout}s",
                "exit_code": -1,
                "duration_ms": duration_ms,
            }
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            span.set_status("internal_error")
            span.set_data("exit_code", -1)
            span.set_data("duration_ms", duration_ms)
            sentry_sdk.capture_exception(e)
            sentry_sdk.metrics.count(
                "ws.command.executed", 1,
                attributes={"command": label, "success": "False"},
            )
            return {
                "stdout": "",
                "stderr": str(e),
                "exit_code": -1,
                "duration_ms": duration_ms,
            }
