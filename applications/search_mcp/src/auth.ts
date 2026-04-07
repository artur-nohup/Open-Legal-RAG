import { createRemoteJWKSet, jwtVerify, type JWTPayload } from "jose";
import type { IncomingMessage } from "node:http";

export class AuthError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "AuthError";
  }
}

// Lazily initialised JWKS — jose caches keys automatically and refreshes on
// cache miss (e.g. after Azure AD key rotation).
let jwks: ReturnType<typeof createRemoteJWKSet> | null = null;

function getJWKS(): ReturnType<typeof createRemoteJWKSet> {
  if (jwks) return jwks;
  const tenantId = process.env.ENTRA_TENANT_ID;
  if (!tenantId) throw new Error("ENTRA_TENANT_ID is not set");
  jwks = createRemoteJWKSet(
    new URL(`https://login.microsoftonline.com/${tenantId}/discovery/v2.0/keys`),
  );
  return jwks;
}

/**
 * Extract and validate a Bearer JWT from the request.
 * Returns the decoded payload on success, throws AuthError on failure.
 */
export async function verifyToken(req: IncomingMessage): Promise<JWTPayload> {
  const tenantId = process.env.ENTRA_TENANT_ID;
  const clientId = process.env.ENTRA_CLIENT_ID;
  if (!tenantId || !clientId) {
    throw new Error("Entra ID auth not configured (missing ENTRA_TENANT_ID or ENTRA_CLIENT_ID)");
  }

  const auth = req.headers.authorization;
  if (!auth?.startsWith("Bearer ")) {
    throw new AuthError(401, "Missing Bearer token");
  }

  const token = auth.slice(7);

  const { payload } = await jwtVerify(token, getJWKS(), {
    issuer: `https://login.microsoftonline.com/${tenantId}/v2.0`,
    audience: [`api://${clientId}`, clientId],
  });

  return payload;
}

/** RFC 9728 Protected Resource Metadata */
export function getProtectedResourceMetadata(baseUrl: string) {
  const clientId = process.env.ENTRA_CLIENT_ID;
  return {
    resource: baseUrl,
    bearer_methods_supported: ["header"],
    // Point to ourselves — we proxy OAuth requests to Entra ID
    authorization_servers: [baseUrl],
    scopes_supported: clientId ? [`api://${clientId}/MCP.Tools`] : [],
  };
}
