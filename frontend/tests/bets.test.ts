import test from "node:test";
import assert from "node:assert/strict";
import { money, pickText, split, toBet, whenText } from "../src/lib/bets.ts";

const fx = { id: 1, home: "Celtic", away: "Motherwell", kickoff_utc: "2026-12-26T15:00:00Z", status: "scheduled", score: null };
const bet = (o: any = {}) => ({ id: 1, market: "1X2", selection: "home", line: null, price: 1.2, stake: 10, status: "pending", profit: null, fixture: fx, ...o });
const at = (iso: string) => new Date(iso).getTime();

test("picks read as what has to happen", () => {
  assert.equal(pickText("1X2", "away", null, "Kilmarnock", "Rangers"), "Rangers to win");
  assert.equal(pickText("1X2", "draw", null, "A", "B"), "Draw");
  assert.equal(pickText("OU25", "under", 2.5, "A", "B"), "Under 2.5 goals");
  assert.equal(pickText("AH", "home", 0.25, "A", "B"), "A +0.25 handicap");
  assert.equal(pickText("AH", "away", -1.5, "A", "B"), "B +1.5 handicap");  // the stored line is the home side's
});

test("kick-off is told relative to now, in Italian time", () => {
  const b = toBet(bet());
  assert.equal(whenText(b, at("2026-12-26T09:00:00Z")), "Today 16:00");
  assert.equal(whenText(b, at("2026-12-25T09:00:00Z")), "Tomorrow 16:00");
  assert.equal(whenText(b, at("2026-12-20T09:00:00Z")), "Sat 26 Dec 16:00");
  assert.equal(whenText(b, at("2026-12-26T15:30:00Z")), "Playing now");
  assert.equal(whenText(b, at("2026-12-26T19:00:00Z")), "Finished, waiting for the result");
  assert.equal(whenText(toBet(bet({ fixture: { ...fx, status: "postponed" } })), at("2026-12-26T09:00:00Z")), "Postponed");
  assert.equal(whenText(toBet(bet({ fixture: { ...fx, status: "finished", score: "2-0" } })), at("2026-12-26T19:00:00Z")), "Finished, result being checked");
});

test("money shows cents only when there are any", () => {
  assert.deepEqual([money(10), money(12.5), money(-10, true), money(26, true), money(0, true), money(-104.37, true)],
    ["€10", "€12.50", "−€10", "+€26", "€0", "−€104.37"]);
});

test("open bets: next kick-off first; results: latest first; refunds are not losses", () => {
  const later = { ...fx, kickoff_utc: "2026-12-27T15:00:00Z" }, old = { ...fx, kickoff_utc: "2026-12-01T15:00:00Z", status: "finished", score: "1-1" };
  const s = split([bet({ id: 5, fixture: later }), bet({ id: 4 }), bet({ id: 3, status: "void", profit: 0, fixture: old }),
    bet({ id: 2, status: "half_won", profit: 3, fixture: { ...old, kickoff_utc: "2026-12-05T15:00:00Z" } }), bet({ id: 1, status: "lost", profit: -10, fixture: old })]);
  assert.deepEqual(s.open.map((b) => b.id), [4, 5]);
  assert.deepEqual(s.done.map((b) => b.id), [2, 3, 1]);
  assert.equal(s.record, "1 won, 1 lost, 1 refunded");
  assert.equal(s.done[1].match, "Celtic 1–1 Motherwell");
  assert.equal(split([]).record, "No finished bets yet");
});

test("a snapshot without match details still shows the bet", () => {
  const b = toBet(bet({ fixture: undefined, match: "Kilmarnock – Rangers", selection: "away" }));
  assert.equal(b.pick, "Rangers to win");
  assert.equal(whenText(b), "Kick-off time not known yet");
});
