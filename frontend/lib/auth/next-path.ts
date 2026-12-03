/** Strict relative same-origin redirect sanitizer blocking open-redirect vectors. */

const BLOCKED_AUTH_PREFIXES = [
  "/login",
  "/mfa",
  "/accept-invite",
  "/forgot-password",
  "/reset-password",
];

function hasControlOrBackslash(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code < 32 || code === 127 || code === 92) {
      return true;
    }
  }
  return false;
}

/**
 * Validate `raw` as a safe same-origin workspace path (`/...`).
 * Rejects protocol schemes, `//host`, backslashes, credentials, and auth routes.
 */
export function sanitizeNextPath(raw: string | null | undefined): string | null {
  if (!raw || typeof raw !== "string") {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 512 || hasControlOrBackslash(trimmed)) {
    return null;
  }

  let decoded = "";
  try {
    decoded = decodeURIComponent(trimmed);
  } catch {
    return null;
  }
  if (!decoded || hasControlOrBackslash(decoded)) {
    return null;
  }
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || decoded.startsWith("//")) {
    return null;
  }
  if (/^\/[^/?#]*@/.test(trimmed)) {
    return null;
  }

  try {
    const parsed = new URL(trimmed, "http://labops.local");
    if (parsed.origin !== "http://labops.local") {
      return null;
    }
    if (!parsed.pathname.startsWith("/") || parsed.pathname.startsWith("//")) {
      return null;
    }
    const lowerPath = parsed.pathname.toLowerCase();
    if (
      BLOCKED_AUTH_PREFIXES.some(
        (prefix) => lowerPath === prefix || lowerPath.startsWith(`${prefix}/`)
      )
    ) {
      return null;
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}

export function appendNextParam(
  targetPath: string,
  nextPath: string | null | undefined
): string {
  const safeNext = sanitizeNextPath(nextPath);
  if (!safeNext) {
    return targetPath;
  }
  const sep = targetPath.includes("?") ? "&" : "?";
  return `${targetPath}${sep}next=${encodeURIComponent(safeNext)}`;
}
