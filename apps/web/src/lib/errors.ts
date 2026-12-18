/** Turn what the API (or the network) said into something a person can act on. Raw server strings are kept only when they
 *  are already plain sentences (e.g. "file is empty"). */
export class ApiError extends Error {
  constructor(message: string, public status = 0, public retryAfter?: number) { super(message); this.name = "ApiError"; }
}

const sentence = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s) + (/[.!?]$/.test(s) ? "" : ".");

export function friendly(e: unknown): string {
  if (e instanceof ApiError) {
    const m = e.message;
    if (e.status === 429) {
      if (/already have \d+ questions/.test(m)) return "You already have a few questions running. They'll finish in a moment; then ask again.";
      const n = e.retryAfter ?? Number(/in (\d+)s/.exec(m)?.[1] ?? 0);
      return n > 0 ? `You're going a little fast. Try again in ${n} second${n === 1 ? "" : "s"}.` : "You're going a little fast. Wait a moment and try again.";
    }
    if (e.status === 413 || /larger than|exceeds/.test(m)) return "That file is too big. The limit is 50 MB; try a smaller export or a sample.";
    if (/unsupported file type/.test(m)) return "Refract reads CSV, TSV and Excel files (.csv, .tsv, .xlsx). Try one of those.";
    if (/file is empty|no data rows/.test(m)) return "That file has no data rows. Check the export and try again.";
    if (/could not (parse|read)/.test(m)) return `Refract couldn't read that file. ${sentence(m.replace(/^could not (parse|read)[^:]*:\s*/, "Details: "))}`;
    if (e.status === 404) return "That item no longer exists. It may have been deleted; reload the page.";
    if (e.status === 502 || e.status === 503 || e.status === 504 || e.status === 0) return "Can't reach the Refract server. Check that it's running, then try again.";
    if (e.status >= 500) return "Something went wrong on our side. Try again; if it keeps happening, the details are in the server log.";
    return sentence(m);
  }
  if (e instanceof TypeError) return "Can't reach the Refract server. Check that it's running, then try again.";
  if (e instanceof Error) return sentence(e.message);
  return "Something went wrong. Try again.";
}

/** A message already worded for people (SSE/stream errors) passes through; bare HTTP-ish ones are reworded. */
export function friendlyMessage(m: string): string {
  const s = /^Request failed \((\d+)\)$/.exec(m);
  if (s) return friendly(new ApiError(m, Number(s[1])));
  if (m === "Lost connection to the server.") return "Lost the connection to the server. Check that it's running, then ask again.";
  return m;
}
