import { test } from "node:test";
import assert from "node:assert/strict";
import { fixAhReason, healthCauses, keepOnToday, legacyStake, liveScoreText, sampleNote, smallSample } from "../src/lib/honesty.ts";

test("bets before the €10 rule are legacy", () => {
  assert.equal(legacyStake("2026-11-24T19:31:44"), true);
  assert.equal(legacyStake("2026-11-25T21:20:59Z"), true);
  assert.equal(legacyStake("2026-11-25T21:21:00Z"), false);
  assert.equal(legacyStake("2026-11-26T10:00:00+00:00"), false);
  assert.equal(legacyStake(null), false);
});
test("a live score older than 20 min is not presented as current", () => {
  assert.equal(liveScoreText("0-0", 12), "0-0 (delayed score, 12 min old)");
  assert.equal(liveScoreText("0-0", 106), "last score seen 0-0, 106 min ago (no newer update yet)");
});
test("headline percentages need a minimum sample", () => {
  assert.equal(smallSample(1), true);
  assert.equal(smallSample(19), true);
  assert.equal(smallSample(20), false);
  assert.equal(smallSample(undefined), true);
  assert.equal(sampleNote(1), "1 settled bet: not meaningful yet (needs 20+)");
});
test("a started unscored match stays on today's list for 12 h", () => {
  const ko = "2026-11-26T20:00:00Z", t = (h: number) => new Date(ko).getTime() + h * 3.6e6;
  assert.equal(keepOnToday(false, ko, null, undefined, t(3.5)), true);   // 23:30Z = 00:30 Rome next day
  assert.equal(keepOnToday(false, ko, "2-1", undefined, t(3.5)), false); // finished with a score: normal day rule
  assert.equal(keepOnToday(false, ko, null, undefined, t(13)), false);
  assert.equal(keepOnToday(false, ko, null, undefined, t(-1)), false);
  assert.equal(keepOnToday(false, ko, null, "postponed", t(3.5)), false); // never keeps a postponed match
  assert.equal(keepOnToday(true, ko, "2-1", undefined, t(1)), true);
});
test("health banner names its causes", () => {
  assert.equal(healthCauses({ results: { state: "STALE", overdue: 18 }, live: { state: "DEGRADED" }, odds: { state: "HEALTHY" } }),
    "results (18 overdue), live");
  assert.equal(healthCauses(null), "");
});
test("away AH reason shows the away line", () => {
  assert.equal(fixAhReason("VALUE: AH away -1 @ 1.90 (B365)", "AH", "away", -1), "VALUE: AH away +1 @ 1.90 (B365)");
  assert.equal(fixAhReason("VALUE: AH home +0.25 @ 2.00", "AH", "home", 0.25), "VALUE: AH home +0.25 @ 2.00");
  assert.equal(fixAhReason("VALUE: OU25 under @ 3.00", "OU25", "under", null), "VALUE: OU25 under @ 3.00");
});
test("a pending bet with an unconfirmed final score says so", async () => {
  const { awaitingText } = await import("../src/lib/honesty.ts");
  assert.equal(awaitingText(null), null);
  assert.equal(awaitingText(undefined), null);
  assert.equal(awaitingText({ score: "2-1", source: "football_data_org", reason: "single source, waiting for confirmation" }),
    "final score 2-1 reported (football data org) — awaiting result confirmation before settling");
  assert.match(awaitingText({ score: "0-0" })!, /one source/);
});
test("Engine B no-bet line explains the rule that blocked it", async () => {
  const { noBetLine } = await import("../src/lib/honesty.ts");
  assert.equal(noBetLine("Next 7 days", undefined, 0.03), "Next 7 days: no matches with an Engine B prediction.");
  const w = { matches: 105, without_odds: 103, without_ou_price: 1, priced: 1, qualified: 0, with_selection: 0,
    best_clean_edge: { ev: -0.023, selection: "under", price: 2.1, match: "Tottenham – Fulham" } };
  assert.equal(noBetLine("Next 7 days", w, 0.03),
    "Next 7 days: 105 matches checked, 103 without bookmaker odds yet, 1 without an over/under 2.5 price, 1 priced; " +
    "0 cleared the +3.0% minimum edge (best: Tottenham – Fulham, under 2.5 @ 2.10, edge -2.3%).");
  assert.match(noBetLine("Last 4 days", { ...w, qualified: 2, without_odds: 0 }, 0.03), /2 cleared the \+3\.0% minimum edge\.$/);
});
test("Engine B sure-favourite line has no edge minimum and names blocked favourites", async () => {
  const { favouriteLine } = await import("../src/lib/honesty.ts");
  assert.equal(favouriteLine("Next 7 days", undefined), "Next 7 days: no matches with an Engine B prediction.");
  const w = { matches: 121, without_odds: 25, without_ou_price: 0, priced: 96, qualified: 2, with_selection: 2,
    best_clean_edge: null, in_betting_leagues: 13,
    blocked_favourites: [{ match: "Porto – Nacional", selection: "home", price: 1.08, market_prob: 0.878, reasons: ["odds 1.08 < 1.15"] }] };
  const line = favouriteLine("Next 7 days", w);
  assert.equal(line, "Next 7 days: 121 matches checked, 13 in the betting leagues, 25 without bookmaker odds yet; " +
    "2 meet the sure-favourite rule. Big favourites not backed: Porto – Nacional (odds 1.08 < 1.15).");
  assert.doesNotMatch(line, /edge|over\/under/);
  assert.match(favouriteLine("Last 4 days", { ...w, qualified: 1, blocked_favourites: [] }), /1 meets the sure-favourite rule\.$/);
});
test("Engine A shows the EV its rule used, and flags a model-only EV below zero", async () => {
  const { ruleEv } = await import("../src/lib/honesty.ts");
  assert.deepEqual(ruleEv({ ev: -0.0356, ev_rule: 0.0253 }), { ev: 0.0253, modelDisagrees: true });
  assert.deepEqual(ruleEv({ ev: 0.114, ev_rule: 0.05 }), { ev: 0.05, modelDisagrees: false });
  assert.deepEqual(ruleEv({ ev: 0.2 }), { ev: 0.2, modelDisagrees: false });   // older export without ev_rule
  assert.deepEqual(ruleEv({}), { ev: null, modelDisagrees: false });
});
test("injury counts never claim that an unlisted club is fully fit", async () => {
  const { availabilityText } = await import("../src/lib/honesty.ts");
  assert.equal(availabilityText(null), "not listed in the report");
  assert.equal(availabilityText({ out: 3, doubtful: 1, suspended: 0, positions: { out: { DEF: 2, FWD: 1 } }, source_url: "x" }),
    "3 out, 1 doubtful (out: 2 DEF, 1 FWD)");
  assert.match(availabilityText({ out: 0, doubtful: 0, suspended: 2, source_url: "x" }), /2 suspended$/);
});
