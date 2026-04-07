"""WebSocket client for communicating with the orchestrator."""

import asyncio
import json
import logging

import websockets
from command_executor import execute_command

logger = logging.getLogger("ws-worker.ws")

HEARTBEAT_INTERVAL = 30  # seconds
RECONNECT_DELAY = 5  # seconds
MAX_RECONNECT_ATTEMPTS = 12  # 60 seconds total


class WorkerWebSocketClient:
    def __init__(self, ws_url: str, workspace_dir: str, shutdown_event: asyncio.Event,
                 teardown_callback=None):
        self.ws_url = ws_url
        self.workspace_dir = workspace_dir
        self.shutdown_event = shutdown_event
        self.teardown_callback = teardown_callback
        self.ws = None

    async def run(self):
        """Main loop: connect, handle messages, reconnect on failure."""
        attempts = 0

        while not self.shutdown_event.is_set():
            try:
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=HEARTBEAT_INTERVAL,
                    ping_timeout=10,
                    close_timeout=5,
                ) as ws:
                    self.ws = ws
                    attempts = 0  # Reset on successful connection
                    logger.info("Connected to orchestrator")

                    await self._handle_messages(ws)

                    # If we get here, clean exit
                    return

            except websockets.ConnectionClosedError as e:
                logger.warning("WebSocket connection closed: %s", e)
            except (ConnectionRefusedError, OSError) as e:
                logger.warning("Connection failed: %s", e)
            except Exception as e:
                logger.exception("Unexpected WebSocket error: %s", e)
            finally:
                self.ws = None

            # Reconnect logic
            attempts += 1
            if attempts >= MAX_RECONNECT_ATTEMPTS:
                logger.error("Max reconnect attempts reached, giving up")
                return

            logger.info("Reconnecting in %ds (attempt %d/%d)", RECONNECT_DELAY, attempts, MAX_RECONNECT_ATTEMPTS)
            await asyncio.sleep(RECONNECT_DELAY)

    async def _handle_messages(self, ws):
        """Process incoming messages from orchestrator."""
        async for raw_message in ws:
            try:
                message = json.loads(raw_message)
            except json.JSONDecodeError:
                logger.warning("Invalid JSON received: %s", raw_message[:200])
                continue

            msg_type = message.get("type")

            if msg_type == "command":
                await self._handle_command(ws, message)
            elif msg_type == "shutdown":
                logger.info("Shutdown requested by orchestrator")
                # Run teardown (validate, re-index, commit, push) BEFORE
                # signalling completion so the orchestrator can merge safely.
                if self.teardown_callback:
                    logger.info("Running teardown before shutdown_complete")
                    await asyncio.to_thread(self.teardown_callback)
                await ws.send(json.dumps({"type": "shutdown_complete"}))
                self.shutdown_event.set()
                return
            else:
                logger.warning("Unknown message type: %s", msg_type)

    async def _handle_command(self, ws, message: dict):
        """Execute a command and send the result back."""
        command = message.get("command", "")
        timeout = message.get("timeout", 120)
        request_id = message.get("request_id", "")

        logger.info("Executing command (request_id=%s): %s", request_id, command[:100])

        # Run in thread to not block event loop
        result = await asyncio.to_thread(
            execute_command, command, self.workspace_dir, timeout
        )

        response = {
            "type": "response",
            "request_id": request_id,
            **result,
        }

        await ws.send(json.dumps(response))
        logger.info("Command complete (request_id=%s, exit_code=%d, %dms)",
                     request_id, result["exit_code"], result["duration_ms"])
