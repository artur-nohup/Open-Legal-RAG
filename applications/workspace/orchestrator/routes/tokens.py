"""Token management with persistent storage, task scoping, and two-phase expiry.

Tokens are stored in a JSON file on Azure Files (/mnt/ws-data/config/.tokens.json).
Each token has:
  - Task scoping: restricted to specific task IDs, or unrestricted ("all")
  - Activation window: how long after creation the token can sit unused
  - Usage lifetime: once first used, how long the token stays active

Token format: <task_scope>--<random>
  - mytask--a8f3b2c1...     (single task)
  - auth-payments--a8f3b2c1... (two tasks, joined by "-")
  - all--a8f3b2c1...        (unrestricted)

Admin token (WS_ADMIN_TOKEN) is a separate bypass and not part of this system.
"""

import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from routes.auth import verify_admin_token

logger = logging.getLogger("ws-orchestrator.routes.tokens")
router = APIRouter(
    prefix="/tokens",
    tags=["tokens"],
    dependencies=[Depends(verify_admin_token)],
)


class TokenStore:
    """Persistent token store backed by a JSON file."""

    def __init__(self, path: str):
        self._path = Path(path)
        self._tokens: list[dict] = []
        self._load()

    def _load(self):
        """Load tokens from JSON file. Start empty if file missing or corrupt."""
        if not self._path.exists():
            self._tokens = []
            return

        try:
            data = self._path.read_text(encoding="utf-8")
            parsed = json.loads(data)
            if isinstance(parsed, list):
                self._tokens = parsed
            else:
                logger.warning(
                    "Token file %s has unexpected format, starting empty",
                    self._path,
                )
                self._tokens = []
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                "Failed to load token file %s: %s — starting empty",
                self._path,
                e,
            )
            self._tokens = []

        logger.info(
            "Loaded %d tokens from %s", len(self._tokens), self._path
        )

    def _save(self):
        """Persist tokens to JSON file."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self._tokens, indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        except OSError as e:
            logger.error("Failed to save token file %s: %s", self._path, e)
            raise

    def _build_token_string(self, task_ids: list[str] | None) -> str:
        """Build the token string: <scope>--<random>."""
        if task_ids is None or len(task_ids) == 0:
            prefix = "all"
        else:
            prefix = "-".join(sorted(task_ids))
        random_part = secrets.token_urlsafe(32)
        return f"{prefix}--{random_part}"

    def _now(self) -> str:
        """Current UTC time as ISO string."""
        return datetime.now(timezone.utc).isoformat()

    def create_token(
        self,
        task_ids: list[str] | None,
        activation_window_hours: int,
        usage_lifetime_hours: int,
        admin: bool = False,
    ) -> dict:
        """Generate a single token, persist, and return token info."""
        token_string = self._build_token_string(task_ids)
        record = {
            "token_string": token_string,
            "task_ids": sorted(task_ids) if task_ids else None,
            "created_at": self._now(),
            "activation_window_hours": activation_window_hours,
            "usage_lifetime_hours": usage_lifetime_hours,
            "first_used_at": None,
            "revoked": False,
            "admin": admin,
        }
        self._tokens.append(record)
        self._save()

        logger.info(
            "Token created: scope=%s activation=%dh lifetime=%dh",
            record["task_ids"] or "all",
            activation_window_hours,
            usage_lifetime_hours,
        )
        return record

    def create_tokens(
        self,
        count: int,
        task_ids: list[str] | None,
        activation_window_hours: int,
        usage_lifetime_hours: int,
        admin: bool = False,
    ) -> list[dict]:
        """Batch-create multiple tokens with the same settings."""
        records = []
        for _ in range(count):
            token_string = self._build_token_string(task_ids)
            record = {
                "token_string": token_string,
                "task_ids": sorted(task_ids) if task_ids else None,
                "created_at": self._now(),
                "activation_window_hours": activation_window_hours,
                "usage_lifetime_hours": usage_lifetime_hours,
                "first_used_at": None,
                "revoked": False,
                "admin": admin,
            }
            records.append(record)
            self._tokens.append(record)

        self._save()

        logger.info(
            "Batch created %d tokens: scope=%s activation=%dh lifetime=%dh",
            count,
            (sorted(task_ids) if task_ids else "all"),
            activation_window_hours,
            usage_lifetime_hours,
        )
        return records

    def validate_token(
        self, token: str, task_id: str | None = None
    ) -> dict | None:
        """Validate a token string. Returns token data or None.

        Checks:
        1. Token exists and is not revoked
        2. Activation window (if never used: created_at + window must be in future)
        3. Usage lifetime (if used: first_used_at + lifetime must be in future)
        4. Task scope (if task_id given and token is scoped)

        On first use, sets first_used_at and persists.
        """
        now = datetime.now(timezone.utc)

        record = None
        for t in self._tokens:
            if t["token_string"] == token and not t["revoked"]:
                record = t
                break

        if record is None:
            return None

        created_at = datetime.fromisoformat(record["created_at"])
        activation_hours = record["activation_window_hours"]
        lifetime_hours = record["usage_lifetime_hours"]

        if record["first_used_at"] is None:
            # Never used: check activation window
            activation_deadline = created_at + timedelta(
                hours=activation_hours
            )
            if now > activation_deadline:
                logger.debug(
                    "Token activation window expired: created=%s window=%dh",
                    record["created_at"],
                    activation_hours,
                )
                return None

            # First use — record the timestamp
            record["first_used_at"] = self._now()
            self._save()
            logger.info(
                "Token first use recorded: scope=%s",
                record["task_ids"] or "all",
            )
        else:
            # Already used: check usage lifetime
            first_used = datetime.fromisoformat(record["first_used_at"])
            expiry = first_used + timedelta(hours=lifetime_hours)
            if now > expiry:
                logger.debug(
                    "Token usage lifetime expired: first_used=%s lifetime=%dh",
                    record["first_used_at"],
                    lifetime_hours,
                )
                return None

        # Task scope check
        if task_id is not None and record["task_ids"] is not None:
            if task_id not in record["task_ids"]:
                logger.debug(
                    "Token scope mismatch: token_tasks=%s requested=%s",
                    record["task_ids"],
                    task_id,
                )
                return None

        return record

    def revoke_token(self, token: str) -> bool:
        """Revoke a token by its full token string. Returns True if found."""
        for t in self._tokens:
            if t["token_string"] == token:
                t["revoked"] = True
                self._save()
                logger.info(
                    "Token revoked: scope=%s", t["task_ids"] or "all"
                )
                return True
        return False

    def list_tokens(self) -> list[dict]:
        """Return all tokens with masked token strings (prefix + first 4 chars of random)."""
        now = datetime.now(timezone.utc)
        result = []
        for t in self._tokens:
            created_at = datetime.fromisoformat(t["created_at"])

            # Determine expiry status
            if t["revoked"]:
                expired = True
            elif t["first_used_at"] is None:
                activation_deadline = created_at + timedelta(
                    hours=t["activation_window_hours"]
                )
                expired = now > activation_deadline
            else:
                first_used = datetime.fromisoformat(t["first_used_at"])
                usage_expiry = first_used + timedelta(
                    hours=t["usage_lifetime_hours"]
                )
                expired = now > usage_expiry

            # Mask the token: show prefix + first 4 chars of random part
            full = t["token_string"]
            if "--" in full:
                prefix, random_part = full.split("--", 1)
                masked = f"{prefix}--{random_part[:4]}..."
            else:
                masked = f"{full[:8]}..."

            result.append(
                {
                    "token_display": masked,
                    "task_ids": t["task_ids"],
                    "created_at": t["created_at"],
                    "activation_window_hours": t["activation_window_hours"],
                    "usage_lifetime_hours": t["usage_lifetime_hours"],
                    "first_used_at": t["first_used_at"],
                    "revoked": t["revoked"],
                    "expired": expired,
                    "admin": t.get("admin", False),
                }
            )
        return result

    def revoke_tokens_for_task(self, task_id: str) -> int:
        """Revoke all tokens scoped to a specific task. Returns count of revoked tokens."""
        count = 0
        for t in self._tokens:
            if t.get("revoked"):
                continue
            if t.get("task_ids") and task_id in t["task_ids"]:
                t["revoked"] = True
                count += 1
        if count > 0:
            self._save()
            logger.info("Revoked %d tokens for task %s", count, task_id)
        return count

    def get_task_ids_for_token(self, token: str) -> list[str] | None:
        """Return the task_ids for a given token string, or None if unrestricted.

        Used by session creation to check scope without re-running full validation.
        Returns None for unrestricted tokens. Returns empty list if token not found.
        """
        for t in self._tokens:
            if t["token_string"] == token and not t["revoked"]:
                return t["task_ids"]
        return []


# ---------------------------------------------------------------------------
# Pydantic models for API
# ---------------------------------------------------------------------------


class CreateTokenRequest(BaseModel):
    task_ids: list[str] | None = Field(
        default=None,
        description="Task IDs the token is scoped to. null or empty = unrestricted.",
    )
    activation_window_hours: int = Field(
        default=168,
        description="Hours the token can sit unused before it expires (default: 7 days).",
        gt=0,
    )
    usage_lifetime_hours: int = Field(
        default=24,
        description="Hours the token stays active after first use (default: 24h).",
        gt=0,
    )
    admin: bool = Field(
        default=False,
        description="Whether this token grants task-admin privileges (CRUD on skills, tasks, documents).",
    )
    count: int = Field(
        default=1,
        description="Number of tokens to create in a batch.",
        ge=1,
        le=100,
    )


class TokenCreatedResponse(BaseModel):
    token_string: str
    task_ids: list[str] | None
    created_at: str
    activation_window_hours: int
    usage_lifetime_hours: int
    admin: bool


class CreateTokensResponse(BaseModel):
    tokens: list[TokenCreatedResponse]


class TokenListItem(BaseModel):
    token_display: str
    task_ids: list[str] | None
    created_at: str
    activation_window_hours: int
    usage_lifetime_hours: int
    first_used_at: str | None
    revoked: bool
    expired: bool
    admin: bool


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------


@router.post("", status_code=201, response_model=CreateTokensResponse)
async def create_token_endpoint(body: CreateTokenRequest, request: Request):
    """Create one or more tokens. The full token string is only shown here."""
    store: TokenStore = request.app.state.token_store

    # Normalize empty list to None (unrestricted)
    task_ids = body.task_ids if body.task_ids else None

    if body.count == 1:
        record = store.create_token(
            task_ids=task_ids,
            activation_window_hours=body.activation_window_hours,
            usage_lifetime_hours=body.usage_lifetime_hours,
            admin=body.admin,
        )
        records = [record]
    else:
        records = store.create_tokens(
            count=body.count,
            task_ids=task_ids,
            activation_window_hours=body.activation_window_hours,
            usage_lifetime_hours=body.usage_lifetime_hours,
            admin=body.admin,
        )

    return CreateTokensResponse(
        tokens=[
            TokenCreatedResponse(
                token_string=r["token_string"],
                task_ids=r["task_ids"],
                created_at=r["created_at"],
                activation_window_hours=r["activation_window_hours"],
                usage_lifetime_hours=r["usage_lifetime_hours"],
                admin=r.get("admin", False),
            )
            for r in records
        ]
    )


@router.get("", response_model=list[TokenListItem])
async def list_tokens_endpoint(request: Request):
    """List all tokens with masked token strings."""
    store: TokenStore = request.app.state.token_store
    return store.list_tokens()


@router.delete("/{token_string:path}", status_code=204)
async def revoke_token_endpoint(token_string: str, request: Request):
    """Revoke a token by its full token string."""
    store: TokenStore = request.app.state.token_store
    if not store.revoke_token(token_string):
        raise HTTPException(
            status_code=404, detail="Token not found"
        )
