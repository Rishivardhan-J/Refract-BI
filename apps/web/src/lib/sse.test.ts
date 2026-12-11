import { describe, expect, it } from "vitest";
import { SSEParser, streamSSE } from "./sse";

describe("SSEParser", () => {
  it("parses CRLF frames split across arbitrary chunk boundaries", () => {
    const p = new SSEParser();
    const wire = "id: 1\r\nevent: step\r\ndata: {\"a\":1}\r\n\r\nid: 2\r\nevent: answer\r\ndata: {\"b\":2}\r\n\r\n";
    const got = [];
    for (let i = 0; i < wire.length; i += 3) got.push(...p.feed(wire.slice(i, i + 3))); // 3-char chunks split \r\n pairs too
    expect(got).toEqual([
      { id: "1", event: "step", data: '{"a":1}' },
      { id: "2", event: "answer", data: '{"b":2}' },
    ]);
  });
  it("ignores keep-alive comments, joins multi-line data, defaults the event name", () => {
    const p = new SSEParser();
    expect(p.feed(": ping\n\n")).toEqual([]);
    expect(p.feed("data: a\ndata: b\n\n")).toEqual([{ id: undefined, event: "message", data: "a\nb" }]);
  });
  it("waits for the blank line before emitting", () => {
    const p = new SSEParser();
    expect(p.feed("event: x\ndata: 1\n")).toEqual([]);
    expect(p.feed("\n")).toHaveLength(1);
  });
});

describe("streamSSE", () => {
  const frame = (id: number, ev: string) => `id: ${id}\nevent: ${ev}\ndata: {}\n\n`;
  const body = (s: string) => new Response(new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(s)); c.close(); } }));

  it("resumes with Last-Event-ID after the connection drops, sends auth, and stops at the terminal event", async () => {
    const calls: Headers[] = [];
    const real = globalThis.fetch;
    globalThis.fetch = (async (_u: unknown, init?: RequestInit) => {
      calls.push(new Headers(init?.headers));
      return calls.length === 1 ? body(frame(1, "step")) : body(frame(2, "answer"));
    }) as typeof fetch;
    try {
      const seen: string[] = [];
      await streamSSE("/x", {
        signal: new AbortController().signal, headers: async () => ({ Authorization: "Bearer t" }), retryDelayMs: 1,
        onMessage: (m) => { seen.push(m.event); return m.event === "answer"; }, onError: () => { throw new Error("no error expected"); },
      });
      expect(seen).toEqual(["step", "answer"]);
      expect(calls[0].get("Authorization")).toBe("Bearer t");
      expect(calls[0].get("Last-Event-ID")).toBeNull();
      expect(calls[1].get("Last-Event-ID")).toBe("1");
    } finally { globalThis.fetch = real; }
  });

  it("does not retry a 404", async () => {
    const real = globalThis.fetch;
    let n = 0;
    globalThis.fetch = (async () => { n += 1; return new Response("no", { status: 404 }); }) as typeof fetch;
    try {
      let err = "";
      await streamSSE("/x", { signal: new AbortController().signal, retryDelayMs: 1, onMessage: () => undefined, onError: (m) => { err = m; } });
      expect(n).toBe(1);
      expect(err).toMatch(/no longer exists/);
    } finally { globalThis.fetch = real; }
  });
});
