/** Minimal Server-Sent Events over fetch. EventSource cannot send an Authorization header, so streams go through
 *  fetch and resume with Last-Event-ID, which the API replays from. */
export interface SSEMessage { id?: string; event: string; data: string }

export class SSEParser {
  private buf = "";
  private id: string | undefined;
  private event = "";
  private data: string[] = [];
  private seenCR = false;

  /** Feed a decoded chunk; returns the complete messages it finished. Handles \n, \r\n and \r line ends. */
  feed(chunk: string): SSEMessage[] {
    const out: SSEMessage[] = [];
    if (this.seenCR && chunk.startsWith("\n")) chunk = chunk.slice(1);
    this.seenCR = chunk.endsWith("\r");
    this.buf += chunk;
    const lines = this.buf.split(/\r\n|\n|\r/);
    this.buf = lines.pop() ?? "";
    for (const line of lines) {
      if (line === "") {
        if (this.data.length) out.push({ id: this.id, event: this.event || "message", data: this.data.join("\n") });
        this.event = ""; this.data = [];
      } else if (line.startsWith(":")) {
        continue; // comment / keep-alive ping
      } else {
        const i = line.indexOf(":");
        const field = i < 0 ? line : line.slice(0, i);
        let value = i < 0 ? "" : line.slice(i + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") this.event = value;
        else if (field === "data") this.data.push(value);
        else if (field === "id") this.id = value;
      }
    }
    return out;
  }
}

export interface StreamOptions {
  signal: AbortSignal;
  headers?: () => Promise<HeadersInit>;
  /** Return true to stop (a terminal event arrived). */
  onMessage: (m: SSEMessage) => boolean | void;
  onError: (message: string) => void;
  maxRetries?: number;
  retryDelayMs?: number;
}

export async function streamSSE(url: string, o: StreamOptions): Promise<void> {
  let lastId = "";
  const max = o.maxRetries ?? 5;
  for (let attempt = 0; attempt <= max; attempt++) {
    if (o.signal.aborted) return;
    try {
      const h = new Headers(o.headers ? await o.headers() : {});
      h.set("Accept", "text/event-stream");
      if (lastId) h.set("Last-Event-ID", lastId);
      const r = await fetch(url, { headers: h, signal: o.signal });
      if (!r.ok || !r.body) {
        // 4xx will not get better by retrying
        if (r.status >= 400 && r.status < 500) return o.onError(r.status === 404 ? "This run no longer exists." : `Request failed (${r.status})`);
        throw new Error(String(r.status));
      }
      const parser = new SSEParser();
      const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const m of parser.feed(value)) {
          if (m.id) lastId = m.id;
          if (o.onMessage(m)) { void reader.cancel(); return; }
        }
      }
      // stream ended without a terminal event: reconnect and resume
    } catch (e) {
      if (o.signal.aborted || (e as Error).name === "AbortError") return;
    }
    await new Promise((res) => setTimeout(res, (o.retryDelayMs ?? 400) * (attempt + 1)));
  }
  if (!o.signal.aborted) o.onError("Lost connection to the server.");
}
