import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import "@fontsource-variable/sofia-sans/index.css";
import "@fontsource-variable/sofia-sans-extra-condensed/index.css";
import "./bets.css";
import { useApi } from "../hooks";
import { type Bet, dateText, money, split, whenText } from "../lib/bets";

/** "Your bets" (owner request 2026-12-25: both engines, simple, not overwhelming). A football pitch: one engine in each
 *  half, the combined result in the centre circle. Open bets are the only bright objects. Nothing else belongs here:
 *  probabilities, closing-line value and quality scores stay on the other pages. */

const LETTER = { won: "W", lost: "L", void: "R", open: "" } as const;
const WORD = { won: "Won", lost: "Lost", void: "Refunded", open: "" } as const;
const FORM = 10;  // like a league table: the latest results only

function Slip({ b }: { b: Bet }) {
  return (
    <li className="slip">
      <p className="slip-when">{whenText(b)}</p>
      <p className="slip-pick">{b.pick}</p>
      <p className="slip-match">{b.match}</p>
      <p className="slip-money"><span>{money(b.stake)} bet</span><span>Pays <b>{money(b.stake * b.price)}</b> if it wins</span></p>
    </li>
  );
}

function Half({ side, name, what, start, balance, raw }: { side: "a" | "b"; name: string; what: string; start: number; balance: number; raw: any[] }) {
  const [all, setAll] = useState(false);
  const { open, done, record } = split(raw);
  const diff = Math.round((balance - start) * 100) / 100;
  return (
    <section className={`half half-${side}`} aria-label={name}>
      <h2>{name}</h2>
      <p className="what">{what}</p>
      <p className="balance">{`€${balance.toFixed(2)}`}</p>
      <p className="diff">{diff === 0 ? `Started with ${money(start)}` : `${money(Math.abs(diff))} ${diff < 0 ? "down" : "up"} from ${money(start)}`}</p>

      <h3>Open bets</h3>
      {open.length ? <ul className="slips">{open.map((b) => <Slip key={b.id} b={b} />)}</ul> : <p className="none">No open bet right now.</p>}

      <h3>Results</h3>
      <p className="record">{record}{done.length > FORM && `. The last ${FORM}:`}</p>
      {done.length > 0 && (
        <>
          <ol className="form" aria-hidden="true">{done.slice(0, FORM).reverse().map((b) => <li key={b.id} className={b.outcome}>{LETTER[b.outcome]}</li>)}</ol>
          <button type="button" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Hide results" : `Show all ${done.length} results`}</button>
          {all && <ul className="done">
            {done.map((b) => (
              <li key={b.id}>
                <div><p className="done-pick">{b.pick}</p><p className="done-match">{b.match}{b.kickoff && <span>{dateText(b.kickoff)}</span>}</p></div>
                <p className={`done-money ${b.outcome}`}><span>{WORD[b.outcome]}</span>{money(b.profit ?? 0, true)}</p>
              </li>
            ))}
          </ul>}
        </>
      )}
    </section>
  );
}

const minutes = (iso: string) => Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 6e4));
const age = (iso: string) => { const m = minutes(iso); return m < 2 ? "just now" : m < 90 ? `${m} minutes ago` : `${Math.round(m / 60)} hours ago`; };

export default function Bets() {
  const { data: a, error: e1 } = useApi<any>("bets?limit=5000", 60000);
  const { data: ov, error: e2 } = useApi<any>("overview", 60000);
  const { data: b, error: e3 } = useApi<any>("engine_b/performance", 60000);
  const { data: hd } = useApi<any>("health_detail", 60000);
  useEffect(() => { const t = document.title; document.title = "Your bets"; return () => { document.title = t; }; }, []);

  const ready = a && ov && b;
  const A = ready && { start: ov.bankroll.starting_bankroll as number, balance: ov.bankroll.equity as number };
  const B = ready && { start: b.bankroll.capital as number, balance: (b.bankroll.current + b.bankroll.open) as number };  // stakes of open bets still count
  const total = A && B ? Math.round((A.balance + B.balance - A.start - B.start) * 100) / 100 : 0;
  return (
    <div className="bets">
      <header>
        <h1>Your bets</h1>
        <p>Virtual money only.{hd && ` Updated ${age(hd.computed_at)}.`}</p>
        <Link to="/">Full dashboard</Link>
      </header>
      {A && B ? (
        <main className="pitch">
          <Half side="a" name="Engine A" what="Looks for prices that are too generous" {...A} raw={a.items} />
          <div className="centre"><p>Both engines</p><p className="total">{money(total, true)}</p><p>since the start</p></div>
          <Half side="b" name="Engine B" what="Backs clear favourites, since 23 December" {...B} raw={b.ledger} />
        </main>
      ) : <p className="wait" role="status">{e1 || e2 || e3 ? "The bets could not be loaded. This page tries again every minute." : "Loading your bets"}</p>}
      <footer>Times are Italian time.</footer>
    </div>
  );
}
