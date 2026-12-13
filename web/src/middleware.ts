import { defineMiddleware } from "astro:middleware";

import { applyHeaders, shouldCompress, wwwRedirect } from "./lib/http";

export const onRequest = defineMiddleware(async (context, next) => {
  const redirect = wwwRedirect(context.request);
  if (redirect) return redirect;

  const response = await next();
  applyHeaders(response.headers);

  if (shouldCompress(context.request, response)) {
    const headers = new Headers(response.headers);
    headers.set("Content-Encoding", "gzip");
    headers.append("Vary", "Accept-Encoding");
    headers.delete("Content-Length");
    return new Response(response.body!.pipeThrough(new CompressionStream("gzip")), {
      status: response.status,
      statusText: response.statusText,
      headers,
    });
  }
  return response;
});
