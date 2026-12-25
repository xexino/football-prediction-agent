// Plain-language view of both engines' bets for the "Your bets" page. Pure, so node can test it.
import { matchState } from "./matchState.ts";

export type Outcome = "open" | "won" | "lost" | "void";
export type Bet = {
  id: number; pick: string; match: string; home: string; away: string; kickoff: string | null; score: string | null; phase?: string;
  price: number; stake: number; outcome: Outcome; profit: number | null;
};

const signed = (x: number) => (x > 0 ? `+${x}` : x < 0 ? `−${Math.abs(x)}` : "0");

/** What has to happen for the bet to win. `line` is the HOME handicap, so it is flipped for an away bet. */
export function pickText(market: string, selection: string, line: number | null | undefined, home: string, away: string): string {
  const team = selection === "home" ? home : away;
  if (market === "1X2") return selection === "draw" ? "Draw" : `${team} to win`;
  if (market === "OU25") return `${selection === "over" ? "Over" : "Under"} 2.5 goals`;
  if (market === "AH") return line == null ? `${team}, handicap` : `${team} ${signed(selection === "home" ? line : -line)} handicap`;
  return `${market} ${selection}`;
}

const OUTCOME: Record<string, Outcome> = { pending: "open", won: "won", half_won: "won", lost: "lost", half_lost: "lost" };

/** Both engines export the match under `fixture`; snapshots made before that field existed only have "Home – Away". */
export function toBet(b: any): Bet {
  const [h, a] = String(b.match ?? "").split(" – ");
  const f = b.fixture ?? { home: h, away: a };
  const score = f.score ?? null;
  return {
    id: b.id, home: f.home, away: f.away, score, kickoff: f.kickoff_utc ?? null,
    phase: f.status === "finished" || f.status === "postponed" ? f.status : undefined,
    pick: pickText(b.market, b.selection, b.line, f.home, f.away),
    match: score ? `${f.home} ${score.replace("-", "–")} ${f.away}` : `${f.home} v ${f.away}`,
    price: b.price, stake: b.stake, outcome: OUTCOME[b.status] ?? "void", profit: b.profit ?? null,
  };
}

const ROME = { timeZone: "Europe/Rome" } as const;
const day = (t: number) => new Date(t).toLocaleDateString("en-CA", ROME);

/** "Today 16:00", "Tomorrow 16:00", "Sat 2 Jan 16:00" — or what is happening with the match right now. */
export function whenText(b: Bet, now: number = Date.now()): string {
  if (!b.kickoff) return "Kick-off time not known yet";
  if (b.score) return "Finished, result being checked";
  const st = matchState(b.kickoff, b.phase, now);
  if (st === "live") return "Playing now";
  if (st === "postponed") return "Postponed";
  if (st === "awaiting") return "Finished, waiting for the result";
  const t = new Date(b.kickoff).getTime();
  const at = new Date(t).toLocaleTimeString("en-GB", { ...ROME, hour: "2-digit", minute: "2-digit" });
  if (day(t) === day(now)) return `Today ${at}`;
  if (day(t) === day(now + 864e5)) return `Tomorrow ${at}`;
  return `${dateText(b.kickoff, true)} ${at}`;
}

export const dateText = (iso: string, weekday = false) =>
  new Date(iso).toLocaleDateString("en-GB", { ...ROME, ...(weekday ? { weekday: "short" } : {}), day: "numeric", month: "short" }).replace(",", "");

/** €10, €12.50, −€10, +€26: cents only when there are any. */
export function money(x: number, sign = false): string {
  const v = Math.round(Math.abs(x) * 100) / 100;
  return `${v === 0 ? "" : x < 0 ? "−" : sign ? "+" : ""}€${Number.isInteger(v) ? v : v.toFixed(2)}`;
}

export const byNewest = (a: Bet, b: Bet) => (b.kickoff ?? "").localeCompare(a.kickoff ?? "") || b.id - a.id;

export function split(raw: any[]) {
  const all = raw.map(toBet).sort(byNewest);
  const done = all.filter((b) => b.outcome !== "open");
  const count = (o: Outcome) => done.filter((b) => b.outcome === o).length;
  const back = count("void");
  return {
    open: all.filter((b) => b.outcome === "open").reverse(), done,  // next kick-off first; latest result first
    record: done.length ? `${count("won")} won, ${count("lost")} lost${back ? `, ${back} refunded` : ""}` : "No finished bets yet",
  };
}
