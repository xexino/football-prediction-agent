import assert from "node:assert/strict";
import { readdirSync, readFileSync, existsSync } from "node:fs";
import { test } from "node:test";
import { byDay, dayText, DECIDES, editionId, type Meeting, numbers, type Paper, reportUrl, settledBets, timeText } from "../src/lib/news.ts";

const root = new URL("../../", import.meta.url);
const paper: Paper = JSON.parse(readFileSync(new URL("frontend/src/data/council-news.json", root), "utf8"));
const at = (iso: string): Meeting => ({ at: iso, report: "x.md", main: true, headline: "h", story: "s", next: { ask: "?", who: "you", when: "w" } });
const bet = (id: number, profit: number | null, settled_at: string | null) => ({
  id, market: "1X2", selection: "away", line: null, price: 1.3, stake: 10, profit, settled_at, status: profit == null ? "pending" : profit > 0 ? "won" : "lost",
  fixture: { home: "Kilmarnock", away: "Rangers", kickoff_utc: "2026-12-26T17:45:00Z", status: "finished", score: "1-4" },
});

test("every council report has its newspaper edition, and every edition its report", () => {
  const reports = readdirSync(new URL("docs/council/cycles/", root)).filter((f) => f.endsWith(".md")).map((f) => `cycles/${f}`);
  const printed = paper.meetings.map((m) => m.report);
  assert.deepEqual(reports.filter((r) => !printed.includes(r)), [], "add an entry to frontend/src/data/council-news.json");
  assert.equal(new Set(printed).size, printed.length);
  for (const r of printed) assert.ok(existsSync(new URL(`docs/council/${r}`, root)), r);
});

test("editions are complete, short and newest first", () => {
  const { meetings, waiting } = paper;
  for (const [i, m] of meetings.entries()) {
    assert.match(m.at, /^\d{4}-\d\d-\d\dT\d\d:\d\dZ$/);
    assert.ok(i === 0 || m.at < meetings[i - 1].at, `${m.at} is out of order`);
    assert.equal(typeof m.main, "boolean");
    assert.ok(m.headline && m.headline.length <= 60, m.headline);
    assert.ok(m.story && m.story.split(/\s+/).length <= 60, `story of ${m.at} is too long`);
    assert.ok(m.next.ask.endsWith("?") && m.next.when.endsWith(".") && m.next.who in DECIDES, `next decision of ${m.at}`);
    const stamp = m.report.match(/^cycles\/(\d{4}-\d\d-\d\d)(?:-(\d{4})(?=-))?/);
    if (stamp) assert.ok(editionId(m).startsWith(stamp[1]) && (!stamp[2] || editionId(m).endsWith(stamp[2])), `${m.report} is filed under ${m.at}`);
  }
  for (const w of waiting) assert.ok(w.ask.endsWith("?") && w.why);
});

test("addresses use UTC like the report, the printed time is Italian", () => {
  const m = at("2026-12-26T23:50Z");
  assert.equal(editionId(m), "2026-12-26-2350");
  assert.equal(`${dayText(m.at)}, ${timeText(m.at)}`, "Sunday 27 December, 00:50");
  assert.ok(reportUrl(m).endsWith("/docs/council/x.md"));
});

test("bets and money come from the ledgers as they stood at the meeting", () => {
  const bets = settledBets([bet(1, 3.33, "2026-12-20T10:00:00Z"), bet(2, null, null)], [bet(1, -10, "2026-12-27T00:45:00Z"), bet(2, 3, "2026-12-27T03:46:33Z")]);
  assert.equal(bets.length, 3);  // the open bet is no news yet
  const night = numbers(bets, at("2026-12-27T00:50Z"), at("2026-12-26T18:50Z"));
  assert.deepEqual([night.a, night.b, night.since.map((b) => `${b.engine}${b.id}`)], [3.33, -10, ["B1"]]);
  const morning = numbers(bets, at("2026-12-27T06:50Z"), at("2026-12-27T00:50Z"));
  assert.deepEqual([morning.a, morning.b, morning.since.map((b) => `${b.engine} ${b.match}, ${b.pick}`)], [3.33, -7, ["B Kilmarnock 1–4 Rangers, Rangers to win"]]);
  assert.equal(numbers(bets, at("2026-12-27T06:50Z")).since.length, 3);  // the first edition has no meeting before it
});

test("meetings are grouped by Italian day", () => {
  const days = byDay([at("2026-12-27T06:50Z"), at("2026-12-26T23:50Z"), at("2026-12-26T18:50Z")]);
  assert.deepEqual(days.map((d) => [d.day, d.meetings.length]), [["Sunday 27 December", 2], ["Saturday 26 December", 1]]);
});
