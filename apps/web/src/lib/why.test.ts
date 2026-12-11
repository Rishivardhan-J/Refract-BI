import { describe, expect, it } from "vitest";
import type { WhyResult } from "./api";
import { contributionRows, headline, num, pct, signed } from "./why";

const base = {
  metric_label: "Total amount", direction: "down", pct: -0.146, previous: { label: "Oct 2025" }, current: { label: "Nov 2025" },
  drivers: [{ dimension: "region" }],
  tables: [{ dimension: "channel", label: "channel", segments: [] },
    { dimension: "region", label: "region", segments: [{ value: "North", delta: 5 }, { value: "West", delta: -26 }, { value: "East", delta: -2 }] }],
} as unknown as WhyResult;

describe("why helpers", () => {
  it("formats numbers like the narration", () => {
    expect(num(156833.66)).toBe((156834).toLocaleString());
    expect(num(12.345)).toBe((12.35).toLocaleString(undefined, { maximumFractionDigits: 2 }));
    expect(signed(-22923)).toBe(`−${(22923).toLocaleString()}`);
    expect(signed(5)).toBe("+5");
    expect(pct(0.1462)).toBe("14.6%");
    expect(pct(-0.5, true)).toBe("−50%");
    expect(pct(null)).toBe("—");
  });
  it("headlines the direction and the periods", () => {
    expect(headline(base)).toBe("Total amount fell 14.6%: Oct 2025 → Nov 2025");
    expect(headline({ ...base, direction: "flat" } as WhyResult)).toBe("Total amount didn't change: Oct 2025 → Nov 2025");
  });
  it("charts the driver's dimension, biggest drop first", () => {
    const c = contributionRows(base);
    expect(c.label).toBe("region");
    expect(c.rows.map((r) => r[0])).toEqual(["West", "East", "North"]);
  });
});
