import { useState } from "react";
import { Link } from "react-router-dom";
import { Pitch } from "./Pitch";
import { useHumanBets } from "./useHumanBets";
import { useApi } from "../hooks";
import { type Bet, dateText, money, whenText } from "../lib/bets";
import { canBet, dots, enginePick, type Engine, type Feed, GOAL_PICKS, type HumanBet, makeBet, type Match, type Pick, pickName, pickSentence, RESULT_PICKS, scoreAll, wallet } from "../lib/human";

/** "Place a bet" (owner request 2026-12-25): Premier League and La Liga, our predictions, a few facts, both formations,
 *  then one €10 virtual bet per match. The bets stay in this browser and never touch the engines' ledgers. */

const pct = (x: number) => `${Math.round(x * 100)}%`;
const when = (m: Match) => whenText({ kickoff: m.kickoff_utc, score: null } as Bet);

function Formation({ m }: { m: Match }) {
  const h = m.teams.home.shape, a = m.teams.away.shape;
  const label = (s: any) => (s ? <><b>{s.shape}</b><span>in {s.used} of the last {s.of} matches</span></> : <span>Formation not known yet</span>);
  return (
    <div className="formation">
      <div className="shapes"><p>{m.home}{label(h)}</p><p>{m.away}{label(a)}</p></div>
      <svg viewBox="-1 -1 107 70" role="img" aria-label={`${m.home} ${h?.shape ?? "unknown"}, ${m.away} ${a?.shape ?? "unknown"}`}>
        <g className="lines">
          <rect width="105" height="68" /><path d="M52.5 0V68M0 13.8H16.5V54.2H0M105 13.8H88.5V54.2H105M0 24.8H5.5V43.2H0M105 24.8H99.5V43.2H105" /><circle cx="52.5" cy="34" r="9.15" />
        </g>
        {h && dots(h.shape, "home").map((d, i) => <circle key={i} className="man" cx={d.x} cy={d.y} r="2.3" />)}
        {a && dots(a.shape, "away").map((d, i) => <circle key={i} className="man away" cx={d.x} cy={d.y} r="2" />)}
      </svg>
      <p className="note">The shape each team uses most. Not the confirmed line-up.</p>
    </div>
  );
}

const missing = (t: any) => (t.missing ? `${t.missing.out + t.missing.suspended}${t.missing.doubtful ? ` (+${t.missing.doubtful} doubtful)` : ""}` : "Not known");
const goals = (t: any) => (t.played ? `${t.scored}–${t.conceded}` : "–");

function Facts({ m }: { m: Match }) {
  const { home: h, away: a } = m.teams;
  const last = (t: any) => (t.last5 ? <span className="last5" aria-label={t.last5.split("").join(" ")}>{t.last5.split("").map((x: string, i: number) => <i key={i} className={x}>{x}</i>)}</span> : "–");
  const rows: [string, any, any][] = [
    ["Points this season", h.points, a.points], ["Last five matches", last(h), last(a)],
    ["Goals for and against, per match", goals(h), goals(a)], ["Players missing", missing(h), missing(a)],
  ];
  const sources = [[m.home, h], [m.away, a]].map(([n, t]) => [n, t.shape?.url ?? t.missing?.source_url]).filter(([, u]) => u);
  return (
    <div className="facts">
      <table>
        <thead><tr><th scope="col">{m.home}</th><td /><th scope="col">{m.away}</th></tr></thead>
        <tbody>{rows.map(([k, x, y]) => <tr key={k}><td>{x}</td><th scope="row">{k}</th><td>{y}</td></tr>)}</tbody>
      </table>
      {sources.length > 0 && <p className="note">Formations and missing players from Starting11: {sources.map(([n, u], i) => <span key={u}>{i > 0 && ", "}<a href={u} target="_blank" rel="noreferrer">{n}</a></span>)}.</p>}
    </div>
  );
}

function Board({ m, stake, mine, broke, onBet, onCancel }: { m: Match; stake: number; mine?: HumanBet; broke: boolean; onBet: (p: Pick) => void; onCancel: () => void }) {
  const cell = (e: Engine | null, p: Pick) => {
    if (!e) return <td>–</td>;
    const chance = p === "under" ? 1 - e.over : e[p];
    const top = enginePick(e, p === "over" || p === "under") === p;
    return <td>{top ? <b className="top">{pct(chance)}</b> : pct(chance)}</td>;
  };
  const row = (p: Pick) => (
    <tr key={p}>
      <th scope="row">{pickName(p, m.home, m.away)}</th>{cell(m.a, p)}{cell(m.b, p)}
      <td className="pays">{m.prices?.[p] ? money(stake * m.prices[p]) : "–"}</td>
      {!mine && <td className="do">{canBet(m, p, Date.now()) && !broke && <button type="button" aria-label={`Bet ${money(stake)} on ${pickSentence(p, m.home, m.away)}`} onClick={() => onBet(p)}>Bet</button>}</td>}
    </tr>
  );
  return (
    <div className="board">
      {mine && (
        <div className="slip" role="status">
          <p className="slip-when">Your bet</p>
          <p className="slip-pick">{pickSentence(mine.pick, m.home, m.away)}</p>
          <p className="slip-money"><span>{money(stake)} bet</span><span>Pays <b>{money(stake * mine.price)}</b> if it wins</span></p>
          <button type="button" onClick={onCancel}>Cancel this bet</button>
        </div>
      )}
      <table>
        <thead><tr><th scope="col">Chance of</th><th scope="col">Engine A</th><th scope="col">Engine B</th><th scope="col">{money(stake)} pays</th>{!mine && <td />}</tr></thead>
        <tbody>{RESULT_PICKS.map(row)}</tbody>
        <tbody>{GOAL_PICKS.map(row)}</tbody>
      </table>
      <p className="note">
        {!m.a && !m.b ? "Our predictions come about a week before the match. " : "White marks what each engine thinks most likely. "}
        {m.prices ? `Prices from ${m.prices.bookmaker}, ${dateText(m.prices.at)}.` : "You can bet once the prices are out."}
        {broke && !mine && " You have no money left to bet until an open bet is decided."}
      </p>
    </div>
  );
}

const hint = (m: Match) => {
  const a = enginePick(m.a, false), b = enginePick(m.b, false);
  if (!a || !b) return "";
  return a === b ? `Engines: ${pickName(a, m.home, m.away)}` : "Engines disagree";
};

export default function Play() {
  const { data: feed, error } = useApi<Feed>("play", 60000);
  const { bets, change, failed } = useHumanBets();
  const [league, setLeague] = useState("ENG1");
  const [chosen, setOpen] = useState<number | null>();  // undefined: nothing clicked yet, so the next match is open
  const [later, setLater] = useState(false);
  const now = Date.now();
  const matches = (feed?.matches ?? []).filter((m) => m.league === league && new Date(m.kickoff_utc).getTime() > now);
  const ready = matches.filter((m) => m.prices), waiting = matches.filter((m) => !m.prices);
  const open = chosen === undefined ? ready[0]?.id : chosen;

  if (!feed) return <Pitch title="Place a bet"><p className="wait" role="status">{error ? "The matches could not be loaded. This page tries again every minute." : "Loading the matches"}</p></Pitch>;
  const cash = wallet(scoreAll(bets, feed, now), feed);
  const mineOn = (m: Match) => bets.find((b) => b.f === m.id);
  const place = (m: Match, p: Pick) => { const b = makeBet(m, p, Date.now()); if (b) change((all) => (all.some((x) => x.f === b.f) ? all : [...all, b])); };

  const game = (m: Match) => {
    const mine = mineOn(m), on = open === m.id;
    return (
      <li key={m.id} className={on ? "game on" : "game"}>
        <button type="button" className="game-head" aria-expanded={on} onClick={() => setOpen(on ? null : m.id)}>
          <span className="game-when">{when(m)}</span><span className="game-name">{m.home} v {m.away}</span>
          <span className={mine ? "game-side mine" : "game-side"}>{mine ? `You: ${pickName(mine.pick, m.home, m.away)}` : hint(m)}</span>
        </button>
        {on && <div className="game-body">
          <Formation m={m} />
          <Board m={m} stake={feed.stake} mine={mine} broke={cash.free < feed.stake} onBet={(p) => place(m, p)} onCancel={() => change((all) => all.filter((b) => b.f !== m.id))} />
          <Facts m={m} />
        </div>}
      </li>
    );
  };
  return (
    <Pitch title="Place a bet" updated={feed.generated_at}>
      <main className="play">
        <div className="bar">
          <div className="leagues" role="group" aria-label="League">
            {feed.leagues.map((l) => <button key={l.code} type="button" aria-pressed={league === l.code} onClick={() => { setLeague(l.code); setOpen(undefined); setLater(false); }}>{l.name}</button>)}
          </div>
          <p>You have <b>{money(cash.free)}</b> to bet. Every bet is {money(feed.stake)}, one per match.</p>
        </div>
        {failed && <p className="alert" role="alert">This browser does not let the page save your bet. Turn off private browsing, then try again.</p>}
        {ready.length > 0 ? <ul className="games">{ready.map(game)}</ul>
          : <p className="none">No match to bet on yet.{waiting[0] && ` The next one is ${waiting[0].home} v ${waiting[0].away}, ${when(waiting[0])}.`} Prices usually come one or two days before a match.</p>}
        {waiting.length > 0 && <>
          <button type="button" aria-expanded={later} onClick={() => setLater(!later)}>{later ? "Hide later matches" : `Show ${waiting.length} later ${waiting.length === 1 ? "match" : "matches"}`}</button>
          {later && <ul className="games">{waiting.map(game)}</ul>}
        </>}
        {bets.length > 0 && <p className="next"><Link to="/versus">See how you do against the engines</Link></p>}
      </main>
    </Pitch>
  );
}
