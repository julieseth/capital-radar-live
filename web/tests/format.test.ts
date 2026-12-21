import { describe, expect, it } from "vitest";

import {
  ago,
  day,
  filingDeadline,
  pct,
  points,
  previousQuarter,
  quarterEnd,
  quarterLabel,
  shares,
  tagFor,
  timestamp,
  usd,
  withQuarter,
} from "../src/lib/format";

describe("format", () => {
  it("gives each quarter's 13F deadline, 45 days after quarter end", () => {
    expect(filingDeadline("2026-Q4")).toBe("Feb 14, 2027");
    expect(filingDeadline("2026-Q1")).toBe("May 15, 2026");
    expect(filingDeadline("2026-Q2")).toBe("Aug 14, 2026");
    expect(filingDeadline("2026-Q3")).toBe("Nov 14, 2026");
  });

  it("says how long ago the pipeline checked", () => {
    const now = Date.parse("2026-12-21T12:00:00Z");
    expect(ago("2026-12-21T11:59:30Z", now)).toBe("just now");
    expect(ago("2026-12-21T11:35:00Z", now)).toBe("25 min ago");
    expect(ago("2026-12-21T09:00:00Z", now)).toBe("3 h ago");
    expect(ago("2026-12-18T12:00:00Z", now)).toBe("3 days ago");
  });

  it("formats dollars compactly with a real minus sign", () => {
    expect(usd(4_200_000_000, true)).toBe("+$4.2B");
    expect(usd(-860_000_000, true)).toBe("−$860.0M");
    expect(usd(612_000_000)).toBe("$612.0M");
    expect(usd(1_360_038_990_203)).toBe("$1.36T");
    expect(usd(0, true)).toBe("$0");
    expect(usd(null)).toBe("–");
  });

  it("formats shares, percentages and points", () => {
    expect(shares(310_200_000)).toBe("310.2M");
    expect(shares(0)).toBe("–");
    expect(pct(0.047)).toBe("+4.7%");
    expect(pct(-0.106)).toBe("−10.6%");
    expect(pct(null)).toBe("–");
    expect(points(0.018)).toBe("+1.8");
  });

  it("handles quarters and dates", () => {
    expect(quarterLabel("2026-Q3")).toBe("Q3 2026");
    expect(previousQuarter("2026-Q1")).toBe("2025-Q4");
    expect(previousQuarter("2026-Q3")).toBe("2026-Q2");
    expect(quarterEnd("2026-Q3")).toBe("Sep 30");
    expect(day("2026-11-14")).toBe("Nov 14");
    expect(day("2026-11-14", true)).toBe("Nov 14, 2026");
    expect(timestamp("2026-12-13T06:10:00+00:00")).toBe("Dec 13, 2026, 06:10 UTC");
  });

  it("keeps the quarter on links only when it is not the latest", () => {
    expect(withQuarter("/stocks/NVDA", "2026-Q3", "2026-Q3")).toBe("/stocks/NVDA");
    expect(withQuarter("/stocks/NVDA", "2026-Q2", "2026-Q3")).toBe("/stocks/NVDA?q=2026-Q2");
    expect(withQuarter("/stocks?sort=net", "2026-Q2", "2026-Q3")).toBe(
      "/stocks?sort=net&q=2026-Q2",
    );
  });

  it("tags splits and corporate actions ahead of status", () => {
    const base = { status: "increased" as const, split_adjusted: false, corporate_action: null };
    expect(tagFor(base)).toBe("increased");
    expect(tagFor({ ...base, split_adjusted: true })).toBe("split");
    expect(tagFor({ ...base, status: "exited", corporate_action: "acquisition" })).toBe("action");
    expect(tagFor({ ...base, corporate_action: "cusip_change" })).toBe("increased");
  });
});
