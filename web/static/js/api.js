// Talking to StockBot on this computer. Every failure becomes one sentence the
// page can show.

export class Problem extends Error {}

async function call(path, options = {}) {
  const { timeout = 30000, ...rest } = options;
  const limit = new AbortController();
  const timer = setTimeout(() => limit.abort(), timeout);
  let answer;
  try {
    answer = await fetch(`/api/${path}`, { ...rest, signal: limit.signal });
  } catch {
    throw new Problem(limit.signal.aborted
      ? "That took too long. Try again."
      : "StockBot isn't running. Type stockbot in Terminal to start it again.");
  } finally {
    clearTimeout(timer);
  }
  let body = null;
  try { body = await answer.json(); } catch { /* handled below */ }
  if (!answer.ok) {
    const problem = new Problem(body?.error ?? "Something went wrong. Try again.");
    problem.body = body;
    problem.status = answer.status;
    throw problem;
  }
  return body;
}

const query = (params) => new URLSearchParams(params).toString();

export const get = (path, params, options) => call(params ? `${path}?${query(params)}` : path, options);
export const post = (path, body = {}, options) => call(path, {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-StockBot": "1" },
  body: JSON.stringify(body),
  ...options,
});
