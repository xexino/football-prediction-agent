// Small, pure wording helpers for the owner-facing pages (council cycle 2026-11-26 00:50).

/** Bets placed before the owner switched to €500 capital / €10 flat stakes (2026-11-25 21:21 UTC) used €1. */
export const STAKE_RULE_CHANGE = "2026-11-25T21:21:00Z";

export function legacyStake(createdAt: string | null | undefined): boolean {
  if (!createdAt) return false;
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(createdAt) ? createdAt : createdAt + "Z"; // export times are UTC
  return new Date(iso).getTime() < new Date(STAKE_RULE_CHANGE).getTime();
}

/** A delayed live score older than this is no longer "the score now". */
export const LIVE_FRESH_MIN = 20;

export function liveScoreText(score: string, ageMin: number): string {
  return ageMin <= LIVE_FRESH_MIN
    ? `${score} (delayed score, ${ageMin} min old)`
    : `last score seen ${score}, ${ageMin} min ago (no newer update yet)`;
}

/** Below this many settled bets, ROI and win rate are not shown as headline percentages. */
export const MIN_SAMPLE = 20;
export const smallSample = (settled: number | null | undefined) => (settled ?? 0) < MIN_SAMPLE;
export const sampleNote = (settled: number | null | undefined) =>
  `${settled ?? 0} settled bet${settled === 1 ? "" : "s"}: not meaningful yet (needs ${MIN_SAMPLE}+)`;

/** Keep a started match without a score on "today" lists for 12 h, so it does not vanish at midnight Rome while it
 *  is still being played or awaiting its result (council cycle 2026-11-26 18:50: an open-bet match disappeared). */
export function keepOnToday(isToday: boolean, kickoffUtc: string, score: string | null | undefined,
                            status?: string | null, now: number = Date.now()): boolean {
  if (isToday) return true;
  if (status === "postponed" || status === "cancelled" || status === "abandoned") return false;
  const age = now - new Date(kickoffUtc).getTime();
  return !score && age > 0 && age < 12 * 3.6e6;
}

/** "results (18 overdue), live" — the components that make overall health not HEALTHY. */
export function healthCauses(components: Record<string, any> | null | undefined): string {
  return Object.entries(components || {})
    .filter(([, c]) => c && c.state && c.state !== "HEALTHY" && c.state !== "UNKNOWN")
    .map(([k, c]) => (k === "results" && c.overdue ? `results (${c.overdue} overdue)` : k))
    .join(", ");
}

/** Reasons stored before 2026-11-27 printed an away AH selection with the HOME line ("AH away -1" for "away +1").
 *  Records are immutable, so the text is corrected for display only. */
export function fixAhReason(reason: string, market?: string, selection?: string, line?: number | null): string {
  if (market !== "AH" || selection !== "away" || line === null || line === undefined || line === 0) return reason;
  const fmt = (x: number) => (x > 0 ? `+${x}` : `${x}`);
  return reason.replace(`AH away ${fmt(line)} @`, `AH away ${fmt(-line)} @`);
}

/** Display only (council 2026-12-03): a pending bet whose match already has a final score that is not yet trusted
 *  enough to settle. Settlements are final, so a lone live-source score waits for confirmation. */
export type AwaitingConfirmation = { score: string; source?: string | null; reason?: string } | null | undefined;
export function awaitingText(a: AwaitingConfirmation): string | null {
  if (!a) return null;
  const src = a.source ? a.source.split(" (")[0].replace(/_/g, " ") : "one source";
  return `final score ${a.score} reported (${src}) — awaiting result confirmation before settling`;
}

/** Display only (council 2026-12-03 06:50): plain-language reason Engine B placed few or no selections, from the
 *  backend replay of its UNCHANGED rules (performance.no_bet_scan). */
export type ScanWindow = { matches: number; without_odds: number; without_ou_price: number; priced: number; qualified: number;
  with_selection: number; best_clean_edge: { ev: number; selection: string; price: number; match: string } | null;
  in_betting_leagues?: number;
  blocked_favourites?: { match: string; selection: string; price: number | null; market_prob: number; reasons: string[] }[] };
/** Same line for the sure-favourite strategy (owner decision 2026-12-23): there is no edge minimum and no O/U price. */
export function favouriteLine(label: string, w: ScanWindow | undefined): string {
  if (!w || !w.matches) return `${label}: no matches with an Engine B prediction.`;
  const parts = [`${label}: ${w.matches} match${w.matches === 1 ? "" : "es"} checked`];
  if (w.in_betting_leagues !== undefined) parts.push(`${w.in_betting_leagues} in the betting leagues`);
  if (w.without_odds) parts.push(`${w.without_odds} without bookmaker odds yet`);
  const tail = `${w.qualified} meet${w.qualified === 1 ? "s" : ""} the sure-favourite rule`;
  const blocked = (w.blocked_favourites ?? []).map((b) => `${b.match} (${b.reasons.join("; ")})`);
  return `${parts.join(", ")}; ${tail}.${blocked.length ? ` Big favourites not backed: ${blocked.join(", ")}.` : ""}`;
}
export function noBetLine(label: string, w: ScanWindow | undefined, minEdge: number): string {
  if (!w || !w.matches) return `${label}: no matches with an Engine B prediction.`;
  const e = (x: number) => `${x >= 0 ? "+" : ""}${(x * 100).toFixed(1)}%`;
  const parts = [`${label}: ${w.matches} match${w.matches === 1 ? "" : "es"} checked`];
  if (w.without_odds) parts.push(`${w.without_odds} without bookmaker odds yet`);
  if (w.without_ou_price) parts.push(`${w.without_ou_price} without an over/under 2.5 price`);
  parts.push(`${w.priced} priced`);
  let tail = `${w.qualified} cleared the ${e(minEdge)} minimum edge`;
  if (w.best_clean_edge && !w.qualified)
    tail += ` (best: ${w.best_clean_edge.match}, ${w.best_clean_edge.selection} 2.5 @ ${w.best_clean_edge.price.toFixed(2)}, edge ${e(w.best_clean_edge.ev)})`;
  return `${parts.join(", ")}; ${tail}.`;
}

/** Display only (council 2026-12-05): Engine A qualifies a bet on the CONSERVATIVE EV (model shrunk 90 % toward the
 *  de-vigged market), not on the model-only EV. Show the one the rule used; flag when the model alone disagrees. */
export function ruleEv(b: { ev?: number | null; ev_rule?: number | null }): { ev: number | null; modelDisagrees: boolean } {
  const ev = b.ev_rule ?? b.ev ?? null;
  return { ev, modelDisagrees: b.ev_rule != null && b.ev != null && b.ev < 0 };
}

/** Display only (owner request 2026-12-25): injury counts per club from a public page. An empty league page or a club
 *  that is not listed is "nothing reported", never "everybody is fit". */
export type ClubAvailability = { out: number; doubtful: number; suspended: number; positions?: Record<string, Record<string, number>>;
  reasons?: Record<string, number>; source_url: string } | null;
export function availabilityText(c: ClubAvailability): string {
  if (!c) return "not listed in the report";
  const parts = [`${c.out} out`, `${c.doubtful} doubtful`];
  if (c.suspended) parts.push(`${c.suspended} suspended`);
  const pos = Object.entries(c.positions?.out ?? {}).map(([p, n]) => `${n} ${p}`).join(", ");
  return parts.join(", ") + (pos ? ` (out: ${pos})` : "");
}
