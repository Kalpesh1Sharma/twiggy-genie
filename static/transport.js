export const session = new AbortController();
export function abandon() {
  session.abort();
}
export async function request(
  path,
  data,
  method = data ? "POST" : "GET",
  signal,
) {
  const token = sessionStorage.token;
  const res = await fetch("/api/" + path, {
    method,
    signal: signal ? AbortSignal.any([signal, session.signal]) : session.signal,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  });
  if (token !== sessionStorage.token)
    throw new DOMException("Old session", "AbortError");
  if (!res.ok) {
    if (res.status === 401 && path !== "login")
      window.dispatchEvent(new Event("expired"));
    if (res.status === 429) {
      const wait = Number(res.headers.get("Retry-After"));
      throw Error(
        wait > 0
          ? "Please wait " +
              Math.ceil(wait) +
              " seconds before sending another request."
          : "Please wait a moment before sending another request.",
      );
    }
    if (res.status >= 500)
      throw Error(
        "Twiggy is temporarily unavailable. Check your bag and orders when you reconnect.",
      );
    const detail = (await res.json().catch(() => ({}))).detail;
    throw Error(
      Array.isArray(detail)
        ? detail.map((x) => x.msg).join(". ")
        : detail || "The server could not complete this request.",
    );
  }
  return res;
}
export async function api(...args) {
  return (await request(...args)).json();
}

async function* lines(response) {
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let partial = "";
  const reader = response.body.getReader();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      partial += decoder.decode(value, { stream: !done });
      const parts = partial.split("\n");
      partial = parts.pop();
      for (const s of parts) yield s.replace(/\r$/, "");
      if (done) break;
    }
    if (partial) yield partial.replace(/\r$/, "");
  } finally {
    await reader.cancel().catch(() => {});
  }
}
export async function ndjson(response, onEvent) {
  let metrics,
    answered = false;
  for await (const line of lines(response)) {
    if (!line.trim()) continue;
    const e = JSON.parse(line);
    if (e.error) throw Error(e.error);
    if (metrics) throw Error("Unexpected data after the final event.");
    if (e.delta || e.recommendations || e.order || e.cart || e.preview)
      answered = true;
    onEvent(e);
    metrics = e.metrics;
  }
  if (!answered || !metrics || metrics.outcome === "interrupted")
    throw Error(
      "Chat interrupted. Check the bag and orders before trying again.",
    );
  return metrics;
}
export async function events(response, onEvent) {
  let parts = [];
  for await (const line of lines(response)) {
    if (line.startsWith("data:")) parts.push(line.slice(5).trimStart());
    if (!line && parts.length) {
      onEvent(JSON.parse(parts.join("\n")));
      parts = [];
    }
  }
}
