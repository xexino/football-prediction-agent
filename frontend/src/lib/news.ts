// "Council news": every council meeting as one newspaper edition. The words are in src/data/council-news.json (newest first); the
// scores and the money come from the engines' own ledgers, so the paper cannot disagree with them. Pure, so node can test it.
import { type Bet, toBet } from "./bets.ts";

/** `check`: nothing to choose, the council only has to verify something. */
export type Who = "you" | "council" | "check" | "engines";
export type Meeting = { at: string; report: string; main: boolean; headline: string; story: string; next: { ask: string; who: Who; when: string } };
export type Waiting = { ask: string; why: string; since?: string };
export type Paper = { waiting: Waiting[]; meetings: Meeting[] };
export type Settled = Bet & { engine: "A" | "B"; settledAt: number };

export const DECIDES: Record<Who, string> = { you: "You decide", council: "The council decides", check: "The council checks this", engines: "The engines decide" };

const ROME = { timeZone: "Europe/Rome" } as const;
const t = (iso: string) => new Date(iso).getTime();

/** Address of an edition: 2026-12-27T12:50Z → 2026-12-27-1250 (UTC, like the report's file name). */
export const editionId = (m: Meeting) => `${m.at.slice(0, 10)}-${m.at.slice(11, 13)}${m.at.slice(14, 16)}`;
export const reportUrl = (m: Meeting) => `https://github.com/xexino/football-prediction-agent/blob/main/docs/council/${m.report}`;

/** "Sunday 27 December" */
export const dayText = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { ...ROME, weekday: "long", day: "numeric", month: "long" }).replace(",", "");
export const timeText = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { ...ROME, hour: "2-digit", minute: "2-digit" });

/** Every settled bet of both engines, oldest first. A bet without a settlement time cannot be placed in an edition and is left out. */
export function settledBets(a: any[], b: any[]): Settled[] {
  const pick = (rows: any[], engine: "A" | "B") => rows.filter((r) => r.settled_at && r.profit != null).map((r) => ({ ...toBet(r), engine, settledAt: t(r.settled_at) }));
  return [...pick(a, "A"), ...pick(b, "B")].sort((x, y) => x.settledAt - y.settledAt);
}

/** What the ledgers said at the meeting: bets settled since the previous one, and each engine's money won or lost until then. */
export function numbers(bets: Settled[], m: Meeting, before?: Meeting) {
  const until = bets.filter((b) => b.settledAt <= t(m.at));
  const sum = (e: "A" | "B") => Math.round(100 * until.filter((b) => b.engine === e).reduce((n, b) => n + (b.profit ?? 0), 0)) / 100;
  return { since: until.filter((b) => !before || b.settledAt > t(before.at)), a: sum("A"), b: sum("B") };
}

/** Meetings grouped by Italian calendar day, in the given order. */
export function byDay(list: Meeting[]): { day: string; meetings: Meeting[] }[] {
  const out: { day: string; meetings: Meeting[] }[] = [];
  for (const m of list) {
    const day = dayText(m.at);
    if (out[out.length - 1]?.day === day) out[out.length - 1].meetings.push(m); else out.push({ day, meetings: [m] });
  }
  return out;
}
