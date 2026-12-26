import test from "node:test";
import assert from "node:assert/strict";
import { canBet, dots, enginePick, fromLink, makeBet, mergeBets, openText, readBets, scoreAll, scoreBet, table, toLink, verdict, wallet, type Feed, type Match } from "../src/lib/human.ts";

const KO = "2026-12-26T12:30:00Z", at = (s: string) => new Date(s).getTime(), before = at("2026-12-25T20:00:00Z"), after = at("2026-12-28T20:00:00Z");
const match = (o: Partial<Match> = {}): Match => ({ id: 1, league: "ENG1", home: "Villa", away: "Leeds", kickoff_utc: KO, teams: { home: {}, away: {} },
  prices: { home: 2.15, draw: 3.5, away: 3.25, over: 1.91, under: 1.91 }, a: { home: 0.3, draw: 0.3, away: 0.4, over: 0.4, goals: [1, 1] },
  b: { home: 0.5, draw: 0.3, away: 0.2, over: 0.55, goals: [2, 1] }, ...o });
const feed = (score: string | null, o: { ko?: string; status?: string } = {}): Feed => ({ generated_at: KO, start: 500, stake: 10, void_hours: 48, leagues: [], matches: [],
  fixtures: { 1: ["Villa", "Leeds", o.ko ?? KO, o.status ?? (score ? "finished" : "scheduled"), score] } });

test("a bet keeps the price and both engines' picks of that moment", () => {
  const b = makeBet(match(), "home", before)!;
  assert.deepEqual([b.pick, b.price, b.a, b.b], ["home", 2.15, { pick: "away", price: 3.25 }, { pick: "home", price: 2.15 }]);
  const g = makeBet(match(), "over", before)!;
  assert.deepEqual([g.a?.pick, g.b?.pick], ["under", "over"]);  // engines answer the same question
  assert.equal(makeBet(match({ a: null }), "home", before)!.a, null);
});

test("no bet after kick-off or without a price", () => {
  assert.equal(makeBet(match(), "home", at(KO)), null);
  assert.equal(makeBet(match({ prices: null }), "home", before), null);
  assert.equal(canBet(match({ prices: { home: 2 } }), "over", before), false);
  assert.equal(enginePick(null, false), null);
});

test("results: win, loss, and still open", () => {
  const b = makeBet(match(), "home", before)!;
  const won = scoreBet(b, feed("2-1"), after);
  assert.deepEqual([won.you, won.a, won.b], [{ result: "won", profit: 11.5 }, { result: "lost", profit: -10 }, { result: "won", profit: 11.5 }]);
  assert.equal(scoreBet(b, feed("1-1"), after).you.result, "lost");
  assert.equal(scoreBet(makeBet(match(), "draw", before)!, feed("1-1"), after).you.profit, 25);
  assert.equal(scoreBet(makeBet(match(), "under", before)!, feed("2-0"), after).you.result, "won");
  assert.equal(scoreBet(makeBet(match(), "over", before)!, feed("2-1"), after).you.result, "won");
  assert.equal(scoreBet(b, feed(null), after).you.result, "open");
  assert.equal(scoreBet(b, { ...feed(null), fixtures: {} }, after).you.result, "open");
});

test("a bet still finds its match when a duplicate was merged and the id changed", () => {
  const b = makeBet(match(), "home", before)!, fx = feed("2-1").fixtures[1];
  assert.equal(scoreBet(b, { ...feed(null), fixtures: { 9: fx } }, after).you.result, "won");
  assert.equal(scoreBet(b, { ...feed(null), fixtures: { 1: ["Hull", "Leeds", KO, "finished", "0-1"] } }, after).you.result, "open");  // id reused by another match
});

test("a reported score is shown while it waits for confirmation, but nothing is won or lost yet", () => {
  const f = feed(null, { status: "finished" });
  f.fixtures[1][5] = "2-1";
  const row = scoreBet(makeBet(match(), "home", before)!, f, at("2026-12-26T15:00:00Z"));
  assert.deepEqual([row.score, row.you.result, row.you.profit, row.a?.result], ["2-1", "open", 0, "open"]);
  assert.equal(verdict(table([row])), "No result yet.");
  assert.equal(openText(row.bet, f, at("2026-12-26T15:00:00Z")), "Finished, result being checked");
});

test("what is happening with an open bet", () => {
  const b = makeBet(match(), "home", before)!;
  assert.equal(openText(b, feed(null), before), "Tomorrow 13:30");
  assert.equal(openText(b, feed(null), at("2026-12-26T13:00:00Z")), "Playing now");
  assert.equal(openText(b, feed(null, { status: "finished" }), at("2026-12-26T15:00:00Z")), "Finished, result being checked");
  assert.equal(openText(b, feed(null, { status: "postponed" }), before), "Postponed");
});

test("a match not played within 48 hours is refunded, as for the engines", () => {
  const b = makeBet(match(), "home", before)!;
  assert.equal(scoreBet(b, feed(null, { status: "postponed" }), at("2026-12-27T12:00:00Z")).you.result, "open");
  assert.deepEqual(scoreBet(b, feed(null, { status: "postponed" }), after).you, { result: "void", profit: 0 });
  assert.equal(scoreBet(b, feed("3-0", { ko: "2027-02-10T19:00:00Z" }), at("2027-02-12T00:00:00Z")).you.result, "void");
  assert.equal(scoreBet(b, feed("3-0", { ko: "2026-12-27T19:00:00Z" }), after).you.result, "won");  // moved by a day
});

test("league table, wallet and verdict", () => {
  const rows = scoreAll([makeBet(match(), "home", before)!], feed("2-1"), after);
  assert.deepEqual(table(rows).map((p) => [p.who, p.played, p.won, p.profit]), [["You", 1, 1, 11.5], ["Engine B", 1, 1, 11.5], ["Engine A", 1, 0, -10]]);
  assert.equal(verdict(table(rows)), "You are level with the best engine.");
  assert.deepEqual(wallet(rows, feed("2-1")), { total: 511.5, free: 511.5 });
  const open = scoreAll([makeBet(match(), "home", before)!], feed(null), before);
  assert.deepEqual(wallet(open, feed(null)), { total: 500, free: 490 });
  assert.equal(verdict(table(open)), "No result yet.");
  assert.match(verdict(table(scoreAll([makeBet(match(), "away", before)!], feed("2-1"), after))), /€21.50 behind/);
});

test("saved bets survive a link; broken or impossible ones are dropped", () => {
  const b = { ...makeBet(match(), "home", before)!, home: "Atlético" };
  assert.deepEqual(fromLink(toLink([b])), [b]);
  assert.deepEqual(readBets("not json"), []);
  assert.deepEqual(fromLink("%%%"), []);
  assert.deepEqual(readBets(JSON.stringify([{ ...b, pick: "both" }, { ...b, price: 0.5 }, { ...b, at: "2026-12-26T13:00:00Z" }, null, 7])), []);  // e.g. placed after kick-off
  assert.deepEqual(mergeBets([b], [{ ...b, pick: "away" }, { ...b, f: 2 }]).map((x) => [x.f, x.pick]), [[1, "home"], [2, "home"]]);
});

test("a formation puts eleven players on their own half", () => {
  for (const s of ["4-2-3-1", "4-4-2", "3-4-1-2", "5-3-2"]) {
    assert.equal(dots(s, "home").length, 11);
    assert.ok(dots(s, "home").every((d) => d.x < 50 && d.y > 0 && d.y < 68) && dots(s, "away").every((d) => d.x > 55));
  }
});
