/**
 * CSRF bootstrap (C-139).
 *
 * Django sets the `csrftoken` cookie while serving the SPA document; this
 * module reads it. There is no CSRF endpoint — C-139 explicitly forbids one.
 *
 * `document.cookie` is the only source, because `CSRF_COOKIE_HTTPONLY` is
 * `False` precisely so the SPA can read it (§16.9 C-458).
 */
const COOKIE_NAME = "csrftoken";

export function readCsrfToken(cookieString: string = document.cookie): string | null {
  const parts = cookieString.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (!trimmed.startsWith(`${COOKIE_NAME}=`)) continue;
    const value = trimmed.slice(COOKIE_NAME.length + 1);
    return decodeURIComponent(value) || null;
  }
  return null;
}

/**
 * Header bag for a state-changing request.
 *
 * Same-origin only: the app never calls another origin, and sending the token
 * to one would be a leak. `withCredentials` is implied by same-origin fetches.
 */
export function csrfHeaders(token: string | null = readCsrfToken()): Record<string, string> {
  return token === null ? {} : { "X-CSRFToken": token };
}
