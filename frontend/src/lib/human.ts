// The owner's own virtual bets ("Place a bet", "You vs engines"). They live only in this browser. Pure, tested with node.
import { type Bet, money, whenText } from "./bets.ts";

export type Pick = "home" | "draw" | "away" | "over" | "under";
export type Side = { pick: Pick; price: number } | null;
export type HumanBet = {
  f: number; league: string; home: string; away: string; kickoff: string; pick: Pick; price: number; at: string;
  a: Side; b: Side;  // what each engine thought most likely on the same question when the bet was placed
};
export type Engine = { home: number; draw: number; away: number; over: number; goals: [number, number] };
export type Match = {
  id: number; league: string; home: string; away: string; kickoff_utc: string; teams: { home: any; away: any };
  prices: any; a: Engine | null; b: Engine | null;
};
export type Feed = {
  generated_at: string; start: number; stake: number; void_hours: number; leagues: { code: string; name: string }[]; matches: Match[];
  fixtures: Record<string, [string, string, string, string, string | null, (string | null)?]>;  // home, away, kick-off, status, settled score, reported score
};
export type Result = "open" | "won" | "lost" | "void";
export type Scored = { result: Result; profit: number };
export type Row = { bet: HumanBet; score: string | null;  // reported; `you`, `a` and `b` stay open until it is confirmed
  you: Scored; a: Scored | null; b: Scored | null };

export const RESULT_PICKS: Pick[] = ["home", "draw", "away"];
export const GOAL_PICKS: Pick[] = ["over", "under"];
const isGoals = (p: Pick) => p === "over" || p === "under";

export const pickName = (p: Pick, home: string, away: string) =>
  ({ home, away, draw: "Draw", over: "Over 2.5 goals", under: "Under 2.5 goals" })[p];
export const pickSentence = (p: Pick, home: string, away: string) => (p === "home" || p === "away" ? `${pickName(p, home, away)} to win` : pickName(p, home, away));

/** The outcome an engine thinks most likely, on the result or on the number of goals. */
export function enginePick(e: Engine | null, goals: boolean): Pick | null {
  if (!e) return null;
  if (goals) return e.over >= 0.5 ? "over" : "under";
  return RESULT_PICKS.reduce((best, p) => (e[p as "home"] > e[best as "home"] ? p : best));
}

export const canBet = (m: Match, p: Pick, now: number) => new Date(m.kickoff_utc).getTime() > now && typeof m.prices?.[p] === "number" && m.prices[p] > 1;

export function makeBet(m: Match, pick: Pick, now: number): HumanBet | null {
  if (!canBet(m, pick, now)) return null;
  const side = (e: Engine | null): Side => { const p = enginePick(e, isGoals(pick)); return p && m.prices[p] ? { pick: p, price: m.prices[p] } : null; };
  return { f: m.id, league: m.league, home: m.home, away: m.away, kickoff: m.kickoff_utc, pick, price: m.prices[pick], at: new Date(now).toISOString(), a: side(m.a), b: side(m.b) };
}

const hits = (p: Pick, h: number, a: number) =>
  p === "home" ? h > a : p === "away" ? a > h : p === "draw" ? h === a : p === "over" ? h + a > 2.5 : h + a < 2.5;

const cents = (x: number) => Math.round(x * 100) / 100;

/** The match a bet belongs to. Duplicate matches are sometimes merged, which retires an id: then find it by its teams. */
function fixtureOf(bet: HumanBet, feed: Feed) {
  const same = (x?: Feed["fixtures"][string]) => !!x && x[0] === bet.home && x[1] === bet.away;
  const byId = feed.fixtures[bet.f];
  if (same(byId)) return byId;
  return Object.values(feed.fixtures).find((x) => same(x) && Math.abs(Date.parse(x[2]) - Date.parse(bet.kickoff)) < 200 * 864e5);
}

/** "Tomorrow 13:30", "Playing now", or why there is no result yet. */
export function openText(bet: HumanBet, feed: Feed, now: number): string {
  const fx = fixtureOf(bet, feed);
  if (fx?.[3] === "finished") return "Finished, result being checked";
  return whenText({ kickoff: fx?.[2] ?? bet.kickoff, score: null, phase: fx?.[3] === "postponed" ? "postponed" : undefined } as Bet, now);
}

/** Same rules as the engines' bets: 90 minutes; refunded when the match is not played within `void_hours`. */
export function scoreBet(bet: HumanBet, feed: Feed, now: number): Row {
  const fx = fixtureOf(bet, feed);
  const deadline = new Date(bet.kickoff).getTime() + feed.void_hours * 3.6e6;
  const moved = !!fx && (new Date(fx[2]).getTime() > deadline || ["postponed", "cancelled", "abandoned"].includes(fx[3]));
  const goals = !moved && fx?.[4] ? fx[4].split("-").map(Number) : null;
  const one = (s: Side): Scored | null => {
    if (!s) return null;
    if (moved && now > deadline) return { result: "void", profit: 0 };
    if (!goals) return { result: "open", profit: 0 };
    return hits(s.pick, goals[0], goals[1]) ? { result: "won", profit: cents(feed.stake * (s.price - 1)) } : { result: "lost", profit: -feed.stake };
  };
  return { bet, score: moved ? null : fx?.[4] ?? fx?.[5] ?? null, you: one({ pick: bet.pick, price: bet.price })!, a: one(bet.a), b: one(bet.b) };
}

export const scoreAll = (bets: HumanBet[], feed: Feed, now: number) =>
  bets.map((b) => scoreBet(b, feed, now)).sort((x, y) => y.bet.kickoff.localeCompare(x.bet.kickoff) || y.bet.f - x.bet.f);

export type Place = { who: "You" | "Engine A" | "Engine B"; played: number; won: number; profit: number };
/** The league table: refunded and open bets do not count. Best profit first; on a tie more wins, then you first. */
export function table(rows: Row[]): Place[] {
  const line = (who: Place["who"], key: "you" | "a" | "b"): Place => {
    const done = rows.map((r) => r[key]).filter((s): s is Scored => !!s && (s.result === "won" || s.result === "lost"));
    return { who, played: done.length, won: done.filter((s) => s.result === "won").length, profit: cents(done.reduce((t, s) => t + s.profit, 0)) };
  };
  return [line("You", "you"), line("Engine A", "a"), line("Engine B", "b")].sort((x, y) => y.profit - x.profit || y.won - x.won);
}

/** Your money: open stakes are still yours until the match is decided. `free` is what you can still bet. */
export function wallet(rows: Row[], feed: Feed) {
  const total = cents(feed.start + rows.reduce((t, r) => t + r.you.profit, 0));
  return { total, free: cents(total - feed.stake * rows.filter((r) => r.you.result === "open").length) };
}

export const verdict = (t: Place[]) => {
  const you = t.find((p) => p.who === "You")!;
  if (!you.played) return "No result yet.";
  const best = Math.max(...t.filter((p) => p.who !== "You").map((p) => p.profit));
  const gap = cents(you.profit - best);
  return gap > 0 ? `You are ${money(gap)} ahead of the best engine.` : gap < 0 ? `You are ${money(-gap)} behind the best engine.` : "You are level with the best engine.";
};

const PICKS = new Set<string>([...RESULT_PICKS, ...GOAL_PICKS]);
const text = (x: unknown) => typeof x === "string" && x.length > 0 && x.length < 80;
const side = (x: any): Side => (x && PICKS.has(x.pick) && Number(x.price) > 1 ? { pick: x.pick, price: Number(x.price) } : null);

/** Bets from storage or from a link: anything malformed is dropped, never trusted. */
export function readBets(json: string | null | undefined): HumanBet[] {
  let raw: unknown;
  try { raw = JSON.parse(json || "[]"); } catch { return []; }
  if (!Array.isArray(raw)) return [];
  return raw.slice(0, 2000).filter((x: any) => x && Number.isInteger(x.f) && text(x.home) && text(x.away) && text(x.league) && PICKS.has(x.pick) && Number(x.price) > 1
    && !Number.isNaN(Date.parse(x.kickoff)) && !Number.isNaN(Date.parse(x.at)) && Date.parse(x.at) < Date.parse(x.kickoff))
    .map((x: any) => ({ f: x.f, league: x.league, home: x.home, away: x.away, kickoff: x.kickoff, pick: x.pick, price: Number(x.price), at: x.at, a: side(x.a), b: side(x.b) }));
}

/** One bet per match; a bet already in this browser is never replaced by one from a link. */
export function mergeBets(mine: HumanBet[], other: HumanBet[]): HumanBet[] {
  const seen = new Set(mine.map((b) => b.f));
  return [...mine, ...other.filter((b) => !seen.has(b.f) && seen.add(b.f))];
}

export const toLink = (bets: HumanBet[]) =>
  btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(bets)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
export function fromLink(s: string | null): HumanBet[] {
  if (!s) return [];
  try { return readBets(new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)))); } catch { return []; }
}

/** Dots for a formation on a 105 x 68 m pitch; the home side attacks to the right. */
export function dots(shape: string, side: "home" | "away"): { x: number; y: number }[] {
  const lines = [1, ...shape.split("-").map(Number)];
  const last = lines.length - 1;
  return lines.flatMap((n, i) => {
    const x = i === 0 ? 5 : 17 + ((i - 1) / Math.max(1, last - 1)) * 28;
    return Array.from({ length: n }, (_, k) => ({ x: side === "home" ? x : 105 - x, y: (68 * (k + 1)) / (n + 1) }));
  });
}
