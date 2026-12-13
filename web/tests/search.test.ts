import { describe, expect, it } from "vitest";

import { search, type SearchEntry } from "../src/lib/search";

const entries: SearchEntry[] = [
  { label: "NVDA", sub: "NVIDIA Corp", href: "/stocks/NVDA", kind: "stock", weight: 50 },
  { label: "NVO", sub: "Novo Nordisk", href: "/stocks/NVO", kind: "stock", weight: 20 },
  { label: "MSFT", sub: "Microsoft Corp", href: "/stocks/MSFT", kind: "stock", weight: 60 },
  {
    label: "Norges Bank Investment Management (Norway)",
    sub: "Sovereign wealth",
    href: "/institutions/1374170",
    kind: "institution",
    weight: 1e12,
  },
  {
    label: "CalPERS",
    sub: "Public pension",
    href: "/institutions/919079",
    kind: "institution",
    weight: 5e11,
  },
];

describe("search", () => {
  it("puts an exact ticker first, then ticker prefixes", () => {
    expect(search(entries, "nvda").map((e) => e.label)).toEqual(["NVDA"]);
    expect(search(entries, "nv").map((e) => e.label)).toEqual(["NVDA", "NVO"]);
  });

  it("matches words of names and institutions", () => {
    expect(search(entries, "micro")[0]?.label).toBe("MSFT");
    expect(search(entries, "norway")[0]?.href).toBe("/institutions/1374170");
    expect(search(entries, "calp")[0]?.label).toBe("CalPERS");
    expect(search(entries, "pension")[0]?.label).toBe("CalPERS");
  });

  it("returns nothing for an empty query", () => {
    expect(search(entries, "  ")).toEqual([]);
  });
});
