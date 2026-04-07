/**
 * OAuth 2.1 proxy for Entra ID.
 *
 * Bridges the gap between what MCP clients expect (RFC 8414, DCR) and what
 * Entra ID provides (OIDC Discovery only, no DCR). The MCP server advertises
 * itself as the authorization server, then proxies authorize/token requests
 * to Entra ID under the hood.
 *
 * Flow:
 *   1. Client discovers AS = this server via /.well-known/oauth-protected-resource
 *   2. Client fetches /.well-known/oauth-authorization-server (RFC 8414) from us
 *   3. Client calls /oauth/register (mock DCR) → gets pre-registered client_id
 *   4. Client redirects user to /oauth/authorize → we redirect to Entra ID
 *   5. Entra ID redirects back to /oauth/callback → we forward to client
 *   6. Client exchanges code at /oauth/token → we proxy to Entra ID
 */

import type { IncomingMessage, ServerResponse } from "node:http";
import crypto from "node:crypto";

function log(endpoint: string, msg: string, data?: unknown) {
  const ts = new Date().toISOString();
  const extra = data ? " " + JSON.stringify(data) : "";
  console.error(`[oauth-proxy] ${ts} ${endpoint}: ${msg}${extra}`);
}

// In-memory state store: maps state → { redirectUri, createdAt }
// Entries expire after 10 minutes.
const STATE_TTL_MS = 10 * 60 * 1000;
const pendingAuths = new Map<string, { redirectUri: string; createdAt: number }>();

function cleanExpired() {
  const now = Date.now();
  for (const [key, val] of pendingAuths) {
    if (now - val.createdAt > STATE_TTL_MS) pendingAuths.delete(key);
  }
}

function getConfig() {
  const tenantId = process.env.ENTRA_TENANT_ID!;
  const clientId = process.env.ENTRA_CLIENT_ID!;
  return { tenantId, clientId };
}

function getBaseUrl(req: IncomingMessage): string {
  const host = req.headers.host || "localhost:8000";
  const proto = req.headers["x-forwarded-proto"] || "https";
  return `${proto}://${host}`;
}

/** Parse URL-encoded or JSON body from POST request */
function parseBody(req: IncomingMessage): Promise<URLSearchParams> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => chunks.push(c));
    req.on("end", () => {
      const body = Buffer.concat(chunks).toString();
      const ct = req.headers["content-type"] || "";
      if (ct.includes("application/json")) {
        const obj = JSON.parse(body);
        const params = new URLSearchParams();
        for (const [k, v] of Object.entries(obj)) params.set(k, String(v));
        resolve(params);
      } else {
        resolve(new URLSearchParams(body));
      }
    });
    req.on("error", reject);
  });
}

function json(res: ServerResponse, status: number, data: unknown) {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(data));
}

// ── RFC 8414: Authorization Server Metadata ──────────────────────────────

export function handleAuthServerMetadata(req: IncomingMessage, res: ServerResponse) {
  const { tenantId, clientId } = getConfig();
  const base = getBaseUrl(req);
  log("metadata", "Serving AS metadata", { base });

  json(res, 200, {
    issuer: `https://login.microsoftonline.com/${tenantId}/v2.0`,
    authorization_endpoint: `${base}/oauth/authorize`,
    token_endpoint: `${base}/oauth/token`,
    registration_endpoint: `${base}/oauth/register`,
    scopes_supported: [`api://${clientId}/MCP.Tools`, "openid", "profile", "email"],
    response_types_supported: ["code"],
    grant_types_supported: ["authorization_code", "refresh_token"],
    token_endpoint_auth_methods_supported: ["none"],
    code_challenge_methods_supported: ["S256"],
  });
}

// ── Mock Dynamic Client Registration ─────────────────────────────────────

export async function handleRegister(req: IncomingMessage, res: ServerResponse) {
  const { clientId } = getConfig();
  const body = await parseBody(req);
  log("register", "DCR request", Object.fromEntries(body.entries()));

  json(res, 201, {
    client_id: clientId,
    client_secret: "",
    client_name: "Claude MCP Client",
    redirect_uris: [],
    grant_types: ["authorization_code", "refresh_token"],
    response_types: ["code"],
    token_endpoint_auth_method: "none",
  });
  log("register", `Returned client_id=${clientId}`);
}

// ── /oauth/authorize → redirect to Entra ID ─────────────────────────────

export function handleAuthorize(req: IncomingMessage, res: ServerResponse) {
  const { tenantId, clientId } = getConfig();
  const base = getBaseUrl(req);
  const url = new URL(req.url || "/", base);

  const redirectUri = url.searchParams.get("redirect_uri") || "";
  const codeChallenge = url.searchParams.get("code_challenge") || "";
  const codeChallengeMethod = url.searchParams.get("code_challenge_method") || "S256";
  const scope = url.searchParams.get("scope") || `api://${clientId}/MCP.Tools`;
  // state is optional per OAuth spec — generate one if missing
  const state = url.searchParams.get("state") || crypto.randomUUID();

  log("authorize", "Incoming", {
    redirectUri,
    scope,
    state: state.slice(0, 8) + "...",
    hasCodeChallenge: !!codeChallenge,
  });

  if (!redirectUri) {
    log("authorize", "ERROR: missing redirect_uri");
    json(res, 400, { error: "missing redirect_uri" });
    return;
  }

  // Store client's redirect_uri so we can forward the code back later
  cleanExpired();
  pendingAuths.set(state, { redirectUri, createdAt: Date.now() });
  log("authorize", `Stored state → redirect_uri=${redirectUri} (${pendingAuths.size} pending)`);

  // Build Entra ID authorize URL — redirect_uri points to OUR callback
  // Strip resource param — Entra v2 doesn't support RFC 8707
  const entraParams = new URLSearchParams({
    client_id: clientId,
    response_type: "code",
    redirect_uri: `${base}/oauth/callback`,
    scope,
    state,
    code_challenge: codeChallenge,
    code_challenge_method: codeChallengeMethod,
  });

  const entraUrl = `https://login.microsoftonline.com/${tenantId}/oauth2/v2.0/authorize?${entraParams}`;
  log("authorize", `Redirecting to Entra ID`);
  res.writeHead(302, { Location: entraUrl });
  res.end();
}

// ── /oauth/callback ← Entra ID redirects here → forward to client ───────

export function handleCallback(req: IncomingMessage, res: ServerResponse) {
  const base = getBaseUrl(req);
  const url = new URL(req.url || "/", base);

  const code = url.searchParams.get("code") || "";
  const state = url.searchParams.get("state") || "";
  const error = url.searchParams.get("error");
  const errorDesc = url.searchParams.get("error_description");

  log("callback", "Received from Entra", {
    hasCode: !!code,
    state: state.slice(0, 8) + "...",
    error: error || undefined,
  });

  const pending = pendingAuths.get(state);
  if (!pending) {
    log("callback", `ERROR: unknown or expired state (${pendingAuths.size} pending)`);
    json(res, 400, { error: "unknown or expired state" });
    return;
  }

  pendingAuths.delete(state);

  // Forward to client's original redirect_uri
  const target = new URL(pending.redirectUri);
  if (error) {
    target.searchParams.set("error", error);
    if (errorDesc) target.searchParams.set("error_description", errorDesc);
    log("callback", `Forwarding error to ${pending.redirectUri}: ${error}`);
  } else {
    target.searchParams.set("code", code);
    log("callback", `Forwarding code to ${pending.redirectUri}`);
  }
  target.searchParams.set("state", state);

  res.writeHead(302, { Location: target.toString() });
  res.end();
}

// ── /oauth/token → proxy to Entra ID token endpoint ─────────────────────

export async function handleToken(req: IncomingMessage, res: ServerResponse) {
  const { tenantId, clientId } = getConfig();
  const base = getBaseUrl(req);

  const params = await parseBody(req);
  log("token", "Incoming request", Object.fromEntries(params.entries()));

  // Rewrite redirect_uri to match what we sent to Entra in /oauth/authorize
  params.set("redirect_uri", `${base}/oauth/callback`);

  // Ensure client_id is set (Claude may not send it)
  if (!params.get("client_id")) params.set("client_id", clientId);

  // Set server-side client_secret for Web platform token exchange
  const clientSecret = process.env.ENTRA_CLIENT_SECRET;
  if (clientSecret) {
    params.set("client_secret", clientSecret);
  } else {
    // Remove empty client_secret (Entra rejects empty string)
    if (!params.get("client_secret")) params.delete("client_secret");
  }

  // Entra v2 doesn't support the resource parameter (RFC 8707) — strip it
  params.delete("resource");

  // Build body manually to avoid URLSearchParams encoding quirks
  // (URLSearchParams encodes ~ as %7E which some providers reject)
  const bodyParts: string[] = [];
  for (const [k, v] of params.entries()) {
    bodyParts.push(`${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
  }
  const body = bodyParts.join("&");

  log("token", "Forwarding to Entra", Object.fromEntries(params.entries()));

  const entraTokenUrl = `https://login.microsoftonline.com/${tenantId}/oauth2/v2.0/token`;

  const entraRes = await fetch(entraTokenUrl, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });

  const entraBody = await entraRes.text();
  if (entraRes.status !== 200) {
    log("token", `ERROR from Entra (${entraRes.status})`, entraBody);
  } else {
    log("token", "Token exchange successful");
  }

  res.writeHead(entraRes.status, {
    "Content-Type": entraRes.headers.get("content-type") || "application/json",
  });
  res.end(entraBody);
}
