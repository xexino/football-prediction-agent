import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Pitch } from "./Pitch";
import { useHumanBets } from "./useHumanBets";
import { useApi } from "../hooks";
import { money } from "../lib/bets";
import { type Feed, fromLink, mergeBets, openText, pickName, type Row, scoreAll, type Scored, type Side, table, toLink, verdict } from "../lib/human";

/** "You vs engines" (owner request 2026-12-25: compare simply). Same matches, same question, same €10 for everyone. */

const WORD = { won: "Won", lost: "Lost", void: "Refunded", open: "" } as const;

function Choice({ who, row, side, score }: { who: string; row: Row; side: Side; score: Scored | null }) {
  return (
    <div className={`choice ${score?.result ?? ""}`}>
      <dt>{who}</dt>
      <dd>{side ? pickName(side.pick, row.bet.home, row.bet.away) : "No prediction"}</dd>
      {score && score.result !== "open" && <dd className="end">{WORD[score.result]} {score.result !== "void" && money(score.profit, true)}</dd>}
    </div>
  );
}

export default function Versus() {
  const { data: feed, error } = useApi<Feed>("play", 60000);
  const { bets, change, failed } = useHumanBets();
  const [params, setParams] = useSearchParams();
  const [copied, setCopied] = useState<"" | "yes" | "no">("");
  const offered = useMemo(() => fromLink(params.get("bets")), [params]);
  const extra = mergeBets(bets, offered).length - bets.length;
  const link = `${location.origin}${location.pathname}#/versus?bets=${toLink(bets)}`;
  const copy = () => navigator.clipboard.writeText(link).then(() => setCopied("yes"), () => setCopied("no"));

  if (!feed) return <Pitch title="You vs engines"><p className="wait" role="status">{error ? "The results could not be loaded. This page tries again every minute." : "Loading the results"}</p></Pitch>;
  const now = Date.now(), rows = scoreAll(bets, feed, now), places = table(rows);
  return (
    <Pitch title="You vs engines" updated={feed.generated_at}>
      <main className="versus">
        {extra > 0 && <div className="alert"><p>This link brings {extra} {extra === 1 ? "bet" : "bets"} from another device.</p>
          <button type="button" onClick={() => { change((all) => mergeBets(all, offered)); setParams({}, { replace: true }); }}>Add {extra === 1 ? "it" : "them"} here</button></div>}
        {failed && <p className="alert" role="alert">This browser does not let the page save bets. Turn off private browsing, then try again.</p>}
        {rows.length === 0 ? <div className="empty-pitch"><p>You have no bets yet. Pick a match, and each engine's choice is saved next to yours.</p><Link className="go" to="/play">Place your first bet</Link></div> : <>
          <p className="verdict">{verdict(places)}</p>
          <table className="places">
            <thead><tr><td /><th scope="col">Won</th><th scope="col">Lost</th><th scope="col">Money</th></tr></thead>
            <tbody>{places.map((p) => <tr key={p.who} className={p.who === "You" ? "you" : undefined}><th scope="row">{p.who}</th><td>{p.won}</td><td>{p.played - p.won}</td><td>{money(p.profit, true)}</td></tr>)}</tbody>
          </table>
          <p className="note">Same matches and {money(feed.stake)} each. An engine's choice is what it thought most likely when you placed your bet. These are not its <Link to="/">own bets</Link>.</p>
          <h2>Match by match</h2>
          <ul className="duels">{rows.map((r) => (
            <li key={r.bet.f}>
              <p className="duel-match">{r.score ? `${r.bet.home} ${r.score.replace("-", "–")} ${r.bet.away}` : `${r.bet.home} v ${r.bet.away}`}{r.you.result === "open" && <span>{openText(r.bet, feed, now)}</span>}</p>
              <dl><Choice who="You" row={r} side={r.bet} score={r.you} /><Choice who="Engine A" row={r} side={r.bet.a} score={r.a} /><Choice who="Engine B" row={r} side={r.bet.b} score={r.b} /></dl>
            </li>))}</ul>
          <h2>Your bets on another device</h2>
          <p className="note">Your bets are saved only in this browser. Open this link on your other device to add them there.</p>
          <button type="button" onClick={copy}>{copied === "yes" ? "Link copied" : "Copy the link"}</button>
          {copied === "no" && <p className="link"><label>Copy this link: <input readOnly value={link} onFocus={(e) => e.target.select()} /></label></p>}
        </>}
      </main>
    </Pitch>
  );
}
