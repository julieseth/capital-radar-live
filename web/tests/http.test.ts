import { describe, expect, it } from "vitest";

import { applyHeaders, shouldCompress, wwwRedirect } from "../src/lib/http";

describe("http", () => {
  it("redirects www to the main domain, keeping path and query", () => {
    const req = new Request("http://www.capitalradarlive.com/stocks/NVDA?q=2026-Q2", {
      headers: { host: "www.capitalradarlive.com" },
    });
    const res = wwwRedirect(req);
    expect(res?.status).toBe(301);
    expect(res?.headers.get("location")).toBe("https://capitalradarlive.com/stocks/NVDA?q=2026-Q2");
    const main = new Request("http://capitalradarlive.com/", {
      headers: { host: "capitalradarlive.com" },
    });
    expect(wwwRedirect(main)).toBeNull();
  });

  it("sets security and cache headers without overriding a route's own", () => {
    const headers = new Headers({ "Cache-Control": "no-store" });
    applyHeaders(headers);
    expect(headers.get("cache-control")).toBe("no-store");
    expect(headers.get("x-content-type-options")).toBe("nosniff");
    expect(headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
  });

  it("compresses text for clients that accept gzip", () => {
    const gzip = new Request("http://x/", { headers: { "accept-encoding": "gzip, br" } });
    const plain = new Request("http://x/");
    const html = () => new Response("<p>hi</p>", { headers: { "content-type": "text/html" } });
    expect(shouldCompress(gzip, html())).toBe(true);
    expect(shouldCompress(plain, html())).toBe(false);
    const font = new Response("x", { headers: { "content-type": "font/woff2" } });
    expect(shouldCompress(gzip, font)).toBe(false);
  });
});
