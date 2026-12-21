import { describe, expect, it, vi } from "vitest";
import { buildStockRows, concentrationAction, hiddenOwnedAction, researchQueue, sinceCall, summarize } from "../lib/stock-list";
import { researchOutcome } from "../lib/outcome";
import { factorKeys } from "../lib/investment";
import type { ResearchRun } from "../lib/types";

const now = new Date("2026-10-16T12:00:00Z");
const run = (ticker: string, rating: string, over: Record<string, unknown> = {}) => ({
  id: `${ticker}-${over.analyzedAt ?? "1"}`, ticker, companyName: `${ticker} Co`, analyzedAt: "2026-10-10T00:00:00Z", marketAsOf: "2026-10-09", asOfPrice: 100, dataMode: "live", score: 0,
  highlights: [], risks: [], thesisKillers: [],
  investmentCase: { factors: Object.fromEntries(factorKeys.map(k => [k, { rating, reason: "r", evidenceDate: "2026-10-01", sources: ["https://x.example/a"] }])), valuationBasis: "Peer comparison", valuationBenchmark: "", growthOutlook: "", strongestCounterargument: "", timing: "", changeMind: "" },
  ...over }) as unknown as ResearchRun;

describe("buildStockRows", () => {
  it("lists owned, followed and researched stocks once each and puts what needs attention first", () => {
    const rows = buildStockRows({
      owned: ["AAA", "BBB", "CCC"], following: ["DDD", "AAA"], now,
      runs: [run("BBB", "Very weak"), run("CCC", "Strong"), run("EEE", "Very strong"), run("CCC", "Mixed", { analyzedAt: "2026-09-01T00:00:00Z", id: "old" })],
    });
    expect(rows.map(r => r.symbol)).toEqual(["AAA", "BBB", "CCC", "EEE", "DDD"]);
    expect(rows[0]).toMatchObject({ owned: true, following: true, action: "Research" });
    expect(rows[0].outcome.verdict).toBe("Not researched");
    expect(rows[1].outcome.verdict).toBe("Sell / Avoid");
    expect(rows.find(r => r.symbol === "CCC")).toMatchObject({ reportCount: 2, action: "Open" });
  });
  it("flags owned stocks with an old report for refresh", () => {
    const rows = buildStockRows({ owned: ["OLD"], following: [], runs: [run("OLD", "Strong", { analyzedAt: "2026-08-01T00:00:00Z", marketAsOf: "2026-07-31" })], now });
    expect(rows[0]).toMatchObject({ action: "Refresh", priority: 2 });
  });
  it("ignores invalid symbols and demo reports", () => {
    const rows = buildStockRows({ owned: ["bad symbol", "ok"], following: ["<script>"], runs: [run("DEMO", "Strong", { dataMode: "demo" })], now });
    expect(rows.map(r => r.symbol)).toEqual(["OK"]);
  });
});

describe("sinceCall", () => {
  const r = run("AAA", "Strong"), o = researchOutcome(r, now);
  it("measures the move since the call and whether it went the verdict's way", () => {
    const buy = researchOutcome(run("B", "Very strong"), now);
    expect(sinceCall(run("B", "Very strong"), buy, { price: 110, date: "2026-10-16" })).toEqual({ movePct: 10, days: 7, right: true });
    expect(sinceCall(run("B", "Very strong"), buy, { price: 90, date: "2026-10-16" })?.right).toBe(false);
    const sell = researchOutcome(run("S", "Very weak"), now);
    expect(sinceCall(run("S", "Very weak"), sell, { price: 90, date: "2026-10-16" })?.right).toBe(true);
  });
  it("needs a real later price at least a week on and a researched stock", () => {
    expect(sinceCall(r, o, undefined)).toBeNull();
    expect(sinceCall(r, o, { price: 0, date: "2026-10-15" })).toBeNull();
    expect(sinceCall(r, o, { price: 105, date: "2026-10-12" })).toBeNull();
    expect(sinceCall(undefined, researchOutcome(undefined), { price: 105, date: "2026-10-15" })).toBeNull();
  });
  it("treats a hold as right while the price stays within 10%", () => {
    const hold = run("H", "Mixed"), ho = researchOutcome(hold, now);
    expect(ho.verdict).toBe("Hold");
    expect(sinceCall(hold, ho, { price: 105, date: "2026-10-16" })?.right).toBe(true);
    expect(sinceCall(hold, ho, { price: 130, date: "2026-10-16" })?.right).toBe(false);
  });
});

describe("summary and research queue", () => {
  const rows = buildStockRows({ owned: ["A", "B", "C", "D"], following: ["F"], runs: [run("B", "Very weak")], now });
  it("counts what needs doing", () => {
    expect(summarize(rows)).toMatchObject({ total: 5, researched: 1, needResearch: 3, reduce: 1 });
  });
  it("queues only owned unresearched stocks within the remaining budget and the cap", () => {
    expect(researchQueue(rows, 10)).toEqual(["A", "C", "D"]);
    expect(researchQueue(rows, 2)).toEqual(["A", "C"]);
    expect(researchQueue(rows, 0)).toEqual([]);
    expect(researchQueue(rows, 10, 1)).toEqual(["A"]);
  });
});

describe("/api/stocks", () => {
  const post = (body: unknown, origin = "https://lab.test") => new Request("https://lab.test/api/stocks", { method: "POST", headers: { origin, "content-type": "application/json" }, body: JSON.stringify(body) });
  it("rejects foreign origins, bad symbols, and stores symbols for the signed-in owner", async () => {
    const upsert = vi.fn(async () => ({ error: null }));
    vi.doMock("@/lib/server/archive", () => ({ archiveContext: async () => ({ owner: "o".repeat(64), db: { from: () => ({ upsert }) } }) }));
    const { POST } = await import("../app/api/stocks/route");
    expect((await POST(post({ symbols: ["NVDA"] }, "https://evil.test"))).status).toBe(403);
    expect((await POST(post({ symbols: ["<x>"] }))).status).toBe(400);
    expect((await POST(post({ symbols: ["nvda", "NVDA", "brk-b"] }))).status).toBe(200);
    expect(upsert).toHaveBeenCalledWith([{ owner_hash: "o".repeat(64), symbol: "NVDA", source: "follow" }, { owner_hash: "o".repeat(64), symbol: "BRK-B", source: "follow" }], expect.anything());
    vi.doUnmock("@/lib/server/archive");
  });
});

describe("hurdle view", () => {
  const cases = [60, 80, 110, 140, 200].map((price, i) => ({ price, weight: [10, 20, 40, 20, 10][i] }));
  const withModel = (over: Record<string, unknown> = {}) => run("HUR", "Mixed", { scenarioDistribution: { cases }, ...over });
  it("derives the price that earns the hurdle from the weighted five-case value", async () => {
    const { hurdleView } = await import("../lib/hurdle");
    const v = hurdleView(withModel())!;
    // expected = 6+16+44+28+20 = 114; at $100 that is +14%, just under 15%
    expect(v.expectedPrice).toBeCloseTo(114, 6); expect(v.expectedReturnPct).toBe(14);
    expect(v.hurdlePrice).toBeCloseTo(114 / 1.15, 6); expect(v.clears).toBe(false); expect(v.gapPct).toBeCloseTo(0.9, 1);
    expect(hurdleView(withModel(), undefined, 0.1)!.clears).toBe(true);
  });
  it("uses a newer price when one is known, otherwise the report price, and needs a full model", async () => {
    const { hurdleView } = await import("../lib/hurdle");
    expect(hurdleView(withModel(), { price: 90, date: "2026-10-15" })).toMatchObject({ referencePrice: 90, fromReport: false, clears: true });
    expect(hurdleView(withModel(), { price: 90, date: "2026-10-01" })).toMatchObject({ referencePrice: 100, fromReport: true });
    expect(hurdleView(run("NOM", "Mixed"))).toBeNull();
    expect(hurdleView(withModel({ scenarioDistribution: { cases: cases.slice(0, 3) } }))).toBeNull();
    expect(hurdleView(undefined)).toBeNull();
  });
});

it("sector names cover AI-cloud holdings that the peer groups do not", async () => {
  const { sectorFor } = await import("../lib/diversification");
  expect(sectorFor("NBIS")).toBe("AI cloud infrastructure"); expect(sectorFor("AMZN")).toBe("Digital platforms"); expect(sectorFor("ZZZZ")).toBe("Unknown");
});

describe("concentration and the owned-position text", () => {
  const rows = (weights: Record<string, number>, rating = "Mixed") => buildStockRows({ owned: ["AMZ", "SML"], following: [], now, weights, runs: [run("AMZ", rating), run("SML", rating)] });
  it("replaces a generic keep with the concentration message, whatever the verdict", () => {
    for (const rating of ["Mixed", "Strong", "Very strong", "Weak"]) {
      const amz = rows({ AMZ: 0.64, SML: 0.04 }, rating).find(r => r.symbol === "AMZ")!;
      expect(amz.ownedAction).toContain("64% of your portfolio");
      expect(amz.ownedAction).toContain("more than twice your 10% single-stock limit");
      expect(amz.ownedAction).not.toMatch(/^Keep/);
      expect(amz.ownedAction).toContain(amz.outcome.verdict.toLowerCase());
    }
  });
  it("uses the outcome's own text when the position is within the limit or the weight is unknown", () => {
    const r = rows({ AMZ: 0.64, SML: 0.04 });
    const sml = r.find(x => x.symbol === "SML")!;
    expect(sml.ownedAction).toBe(sml.outcome.ownedAction);
    const unknown = rows({}).find(x => x.symbol === "AMZ")!;
    expect(unknown.ownedAction).toBe(unknown.outcome.ownedAction);
  });
  it("uses the softer wording between one and two times the limit", () => {
    const o = researchOutcome(run("AMZ", "Mixed"), now);
    expect(concentrationAction(0.15, o)).toContain("above your 10% single-stock limit. Do not add; consider reducing");
    expect(concentrationAction(0.10, o)).toBe(o.ownedAction);
  });
  it("puts a position over twice the limit at the top, ahead of stocks that merely need a refresh", () => {
    const r = rows({ AMZ: 0.64, SML: 0.04 }, "Strong");
    expect(r[0].symbol).toBe("AMZ");
    expect(r[0].priority).toBe(1);
  });
  it("ignores weights for stocks you only follow", () => {
    const r = buildStockRows({ owned: [], following: ["AMZ"], now, weights: { AMZ: 0.64 }, runs: [run("AMZ", "Strong")] });
    expect(r[0].weight).toBeUndefined();
    expect(r[0].ownedAction).toBe(r[0].outcome.ownedAction);
  });
});

describe("portfolio numbers hidden", () => {
  it("never shows a weight, a percentage or a concentration claim for an owned stock while hidden", () => {
    const rows = buildStockRows({ owned: ["AMZ"], following: [], now, weights: { AMZ: 0.64 }, hidePortfolio: true, runs: [run("AMZ", "Strong")] });
    const amz = rows[0];
    expect(amz.weight).toBeUndefined();
    expect(amz.ownedAction).toBe(hiddenOwnedAction(amz.outcome));
    expect(amz.ownedAction).not.toMatch(/%|×|twice|single-stock/);
    expect(amz.ownedAction).toContain("Your position size is hidden");
  });
  it("keeps the verdict visible while hidden and does not reveal weight through row priority", () => {
    const hidden = buildStockRows({ owned: ["AMZ", "SML"], following: [], now, weights: { AMZ: 0.64, SML: 0.04 }, hidePortfolio: true, runs: [run("AMZ", "Strong"), run("SML", "Strong")] });
    expect(hidden.every(r => r.weight === undefined && r.priority !== 1)).toBe(true);
    expect(hidden.find(r => r.symbol === "AMZ")!.ownedAction).toContain("The research verdict is");
  });
  it("restores the concentration wording as soon as numbers are shown", () => {
    const shown = buildStockRows({ owned: ["AMZ"], following: [], now, weights: { AMZ: 0.64 }, hidePortfolio: false, runs: [run("AMZ", "Strong")] });
    expect(shown[0].ownedAction).toContain("64% of your portfolio");
  });
});
