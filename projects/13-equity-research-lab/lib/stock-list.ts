import type { ResearchRun } from "./types";
import { researchOutcome, latestByTicker, isRated, type Outcome } from "./outcome";
import { hurdleView, type HurdleView } from "./hurdle";
import { DEFAULT_LIMITS } from "./diversification";

/** Pure model behind the "My stocks" home: one row per stock you own, follow or have researched. */
export type StockRow = {
  symbol: string; companyName: string; owned: boolean; following: boolean;
  outcome: Outcome; report?: ResearchRun; reportCount: number;
  sinceCall: { movePct: number; days: number; right: boolean | null } | null;
  hurdle: HurdleView | null;
  /** Share of your portfolio (0 to 1) when known; only a percentage is ever shown. */
  weight?: number;
  /** What to do with an owned position. Concentration overrides a generic "keep" so the card cannot contradict the brief. */
  ownedAction: string;
  priority: number; action: "Research" | "Refresh" | "Open";
};
export type Price = { price: number; date: string };

const dayMs = 86400000;
const valid = (t: string) => /^[A-Z][A-Z.\-]{0,9}$/.test(t);

/** How the call has done since it was made, using a later known price. Not a forecast of anything. */
export function sinceCall(run: ResearchRun | undefined, outcome: Outcome, latest: Price | undefined) {
  if (!run || !latest || !(latest.price > 0) || !(run.asOfPrice > 0) || outcome.verdict === "Not researched") return null;
  const days = Math.round((Date.parse(latest.date.slice(0, 10)) - Date.parse((run.marketAsOf ?? run.analyzedAt).slice(0, 10))) / dayMs);
  if (!Number.isFinite(days) || days < 7) return null;
  const movePct = Number(((latest.price / run.asOfPrice - 1) * 100).toFixed(1));
  const right = outcome.verdict === "Buy / Add" ? movePct > 0 : outcome.verdict === "Trim" || outcome.verdict === "Sell / Avoid" ? movePct < 0 : Math.abs(movePct) <= 10;
  return { movePct, days, right };
}

/** Over the single-stock limit, whatever the verdict says. Matches the morning brief and the holdings advice. */
/** Owned-card text while portfolio numbers are hidden: no weight, no concentration claim, no keep/trim wording. */
export function hiddenOwnedAction(o: Outcome): string {
  const verdict = o.verdict === "Not researched" ? "" : `The research verdict is ${o.verdict.toLowerCase()}. `;
  return `${verdict}Your position size is hidden. Choose Show numbers to check it against your concentration limit.`;
}

export function concentrationAction(weight: number | undefined, o: Outcome, limit: number = DEFAULT_LIMITS.singleStock): string {
  if (weight == null || !(weight > limit)) return o.ownedAction;
  const pct = `${Math.round(weight * 100)}%`, lim = `${Math.round(limit * 100)}%`;
  const verdict = o.verdict === "Not researched" ? "" : ` The research verdict is ${o.verdict.toLowerCase()}${o.confidence ? ` with ${o.confidence.toLowerCase()} confidence` : ""}; that is a view on the company, not on your concentration.`;
  return weight > 2 * limit
    ? `This is ${pct} of your portfolio, more than twice your ${lim} single-stock limit. Do not add; reducing toward the limit matters more than the verdict.${verdict}`
    : `This is ${pct} of your portfolio, above your ${lim} single-stock limit. Do not add; consider reducing toward the limit.${verdict}`;
}

function priority(owned: boolean, following: boolean, o: Outcome, weight?: number): number {
  if (owned && weight != null && weight > 2 * DEFAULT_LIMITS.singleStock) return 1;
  if (o.verdict === "Not researched") {
    if (o.screen?.label === "Skip for now" && owned) return 1;
    if (o.screen?.label === "Worth a deep look") return owned ? 2 : 3;
    return owned ? 0 : following ? 5 : 6;
  }
  if (owned && (o.verdict === "Sell / Avoid" || o.verdict === "Trim")) return 1;
  if (owned && o.needsRefresh) return 2;
  if (o.verdict === "Buy / Add") return 3;
  return owned ? 4 : 6;
}

export function buildStockRows(input: { owned: string[]; following: string[]; runs: ResearchRun[]; prices?: Record<string, Price>; weights?: Record<string, number>; hidePortfolio?: boolean; now?: Date }): StockRow[] {
  const now = input.now ?? new Date();
  const latest = latestByTicker(input.runs);
  const counts = new Map<string, number>();
  for (const r of input.runs) if (r.dataMode !== "demo") counts.set(r.ticker, (counts.get(r.ticker) ?? 0) + 1);
  const owned = new Set(input.owned.map(s => s.toUpperCase()).filter(valid));
  const following = new Set(input.following.map(s => s.toUpperCase()).filter(valid));
  // A stock that was only given a free quick screen is listed only if you own or follow it.
  const symbols = new Set([...owned, ...following, ...[...latest.entries()].filter(([, r]) => isRated(r)).map(([k]) => k)]);
  const rows = [...symbols].map((symbol): StockRow => {
    const report = latest.get(symbol), outcome = researchOutcome(report, now);
    const isOwned = owned.has(symbol), isFollowing = following.has(symbol);
    const weight = isOwned && !input.hidePortfolio ? input.weights?.[symbol] : undefined;
    return {
      symbol, companyName: report?.companyName ?? symbol, owned: isOwned, following: isFollowing, outcome, report, reportCount: counts.get(symbol) ?? 0,
      sinceCall: sinceCall(report, outcome, input.prices?.[symbol]), hurdle: hurdleView(report, input.prices?.[symbol]), weight, ownedAction: isOwned && input.hidePortfolio ? hiddenOwnedAction(outcome) : concentrationAction(weight, outcome), priority: priority(isOwned, isFollowing, outcome, weight),
      action: !report || outcome.verdict === "Not researched" ? "Research" : outcome.needsRefresh ? "Refresh" : "Open",
    };
  });
  return rows.sort((a, b) => a.priority - b.priority || Number(b.owned) - Number(a.owned) || a.symbol.localeCompare(b.symbol));
}

export function summarize(rows: StockRow[]) {
  const researched = rows.filter(r => r.outcome.verdict !== "Not researched");
  return {
    total: rows.length, researched: researched.length,
    needResearch: rows.filter(r => r.owned && r.action === "Research").length,
    needRefresh: rows.filter(r => r.owned && r.action === "Refresh").length,
    buy: rows.filter(r => r.outcome.verdict === "Buy / Add").length,
    reduce: rows.filter(r => r.owned && (r.outcome.verdict === "Trim" || r.outcome.verdict === "Sell / Avoid")).length,
  };
}

/** Owned stocks (not funds) that have no usable report, capped so one click cannot overspend. */
export function researchQueue(rows: StockRow[], remaining: number, max = 10): string[] {
  const want = rows.filter(r => r.owned && r.action === "Research").map(r => r.symbol);
  return want.slice(0, Math.max(0, Math.min(max, remaining)));
}
