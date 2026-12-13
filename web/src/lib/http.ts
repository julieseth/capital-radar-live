/** Response policy for rendered pages: redirects, headers and compression. */

export const CANONICAL_HOST = "capitalradarlive.com";

/** www.capitalradarlive.com/... -> https://capitalradarlive.com/... (301). */
export function wwwRedirect(request: Request): Response | null {
  const host = (request.headers.get("host") ?? "").toLowerCase().replace(/:\d+$/, "");
  if (host !== `www.${CANONICAL_HOST}`) return null;
  const url = new URL(request.url);
  return new Response(null, {
    status: 301,
    headers: { Location: `https://${CANONICAL_HOST}${url.pathname}${url.search}` },
  });
}

const SECURITY_HEADERS: Record<string, string> = {
  "Content-Security-Policy": [
    "default-src 'self'",
    "img-src 'self' data:",
    "style-src 'self' 'unsafe-inline'",
    "script-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; "),
  "Strict-Transport-Security": "max-age=31536000",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "strict-origin-when-cross-origin",
  "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
};

export function applyHeaders(headers: Headers): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (!headers.has(name)) headers.set(name, value);
  }
  // Data changes at most a few times a day; browsers may reuse a page for 5 minutes.
  if (!headers.has("Cache-Control")) headers.set("Cache-Control", "public, max-age=300");
}

const COMPRESSIBLE = /^(text\/|application\/(json|javascript|xml)|image\/svg)/;

export function shouldCompress(request: Request, response: Response): boolean {
  if (!response.body || response.headers.has("Content-Encoding")) return false;
  if (response.status === 204 || response.status === 304) return false;
  if (!COMPRESSIBLE.test(response.headers.get("Content-Type") ?? "")) return false;
  return /\bgzip\b/.test(request.headers.get("Accept-Encoding") ?? "");
}
