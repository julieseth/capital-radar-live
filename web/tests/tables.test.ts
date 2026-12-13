import { describe, expect, it } from "vitest";

import { changeTab, changesForTab, paginate, splitRatio, toCsv } from "../src/lib/tables";
import type { Change } from "../src/lib/types";

function change(key: string, over: Partial<Change>): Change {
  return {
    key,
    ticker: key,
    cusip: `${key}000000`.slice(0, 9),
    name: key,
    sector: "Other",
    share_type: "SH",
    put_call: null,
    status: "increased",
    split_adjusted: false,
    corporate_action: null,
    prev_cusip: null,
    prev_shares: 100,
    curr_shares: 120,
    prev_value_usd: 1000,
    curr_value_usd: 1200,
    pct_change: 0.2,
    est_flow_usd: 200,
    ...over,
  };
}

describe("tables", () => {
  it("paginates and clamps the page number", () => {
    const rows = Array.from({ length: 60 }, (_, i) => i);
    expect(paginate(rows, "2")).toMatchObject({ page: 2, pages: 3, from: 26, to: 50, total: 60 });
    expect(paginate(rows, "99").page).toBe(3);
    expect(paginate(rows, "abc").page).toBe(1);
    expect(paginate([], null)).toMatchObject({ page: 1, pages: 1, from: 0, to: 0 });
  });

  it("falls back to the largest tab", () => {
    expect(changeTab("exited")).toBe("exited");
    expect(changeTab("<script>")).toBe("largest");
  });

  it("filters tabs like the headline counts: stocks only, no splits or mergers", () => {
    const rows = [
      change("BIG", { est_flow_usd: -900, status: "decreased" }),
      change("SMALL", { est_flow_usd: 50 }),
      change("FLAT", { status: "unchanged", est_flow_usd: 0 }),
      change("SPLIT", { split_adjusted: true, est_flow_usd: null }),
      change("MERGED", { status: "exited", corporate_action: "acquisition", est_flow_usd: null }),
      change("CALL", { put_call: "CALL", est_flow_usd: null }),
      change("BOND", { share_type: "PRN", est_flow_usd: null }),
    ];
    expect(changesForTab(rows, "largest").map((c) => c.key)).toEqual([
      "BIG",
      "SMALL",
      "MERGED",
      "SPLIT",
    ]);
    expect(changesForTab(rows, "exited")).toEqual([]);
    expect(changesForTab(rows, "increased").map((c) => c.key)).toEqual(["SMALL"]);
    expect(changesForTab(rows, "all")).toHaveLength(5);
  });

  it("describes clean split ratios only", () => {
    expect(splitRatio(3_000_000, 30_100_000)).toBe("10:1 split");
    expect(splitRatio(1_000, 500)).toBe("1:2 reverse split");
    expect(splitRatio(1_000, 1_700)).toBeNull();
  });

  it("writes CSV that spreadsheets cannot run as formulas", () => {
    const csv = toCsv(
      ["a", "b"],
      [
        ["=HYPERLINK(1)", -5],
        ['say "hi", ok', null],
      ],
    );
    expect(csv).toBe('a,b\r\n\'=HYPERLINK(1),-5\r\n"say ""hi"", ok",\r\n');
  });
});
