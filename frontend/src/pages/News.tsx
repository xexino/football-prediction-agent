import { type CSSProperties, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import "@fontsource-variable/stix-two-text/wght.css";
import "./news.css";
import { Pitch } from "./Pitch";
import paper from "../data/council-news.json";
import { useApi } from "../hooks";
import { dateText, money } from "../lib/bets";
import { byDay, dayText, DECIDES, editionId, type Meeting, numbers, type Paper, reportUrl, settledBets, timeText } from "../lib/news";

/** "Council news" (owner request 2026-12-27): each council meeting reads like a newspaper report and names the next decision.
 *  A pink sports paper on the pitch; the decision is a hole in the paper, so the grass shows through. */

const { meetings, waiting } = paper as Paper;
const DAYS = 3;  // earlier meetings shown before "Show all"

export default function News() {
  const { id } = useParams();
  const { data: a } = useApi<any>("bets?limit=5000", 60000);
  const { data: b } = useApi<any>("engine_b/performance", 60000);
  const [all, setAll] = useState(false);
  const headline = useRef<HTMLHeadingElement>(null);
  const shown = useRef(id);
  const i = id ? meetings.findIndex((m) => editionId(m) === id) : 0;
  const bets = useMemo(() => (a && b ? settledBets(a.items, b.ledger) : null), [a, b]);
  useEffect(() => {  // another edition: start reading at its headline
    if (shown.current === id) return;
    shown.current = id;
    window.scrollTo(0, 0);
    headline.current?.focus({ preventScroll: true });
  }, [id]);

  if (i < 0) return <Pitch title="Council news" bare><main className="paper"><h1>Council news</h1><p className="lead">There is no meeting at this address. <Link to="/news">Read the latest one</Link></p></main></Pitch>;
  const m = meetings[i], after: Meeting | undefined = meetings[i - 1], n = bets && numbers(bets, m, meetings[i + 1]);
  const days = byDay(meetings.slice(i + 1));
  return (
    <Pitch title="Council news" bare>
      <main className="paper">
        <div className="mast">
          <h1>Council news</h1>
          <p><time dateTime={m.at}>{dayText(m.at)}, {timeText(m.at)}</time>{after && <Link to="/news">Go to the latest meeting</Link>}</p>
        </div>

        <article>
          <h2 className="head" ref={headline} tabIndex={-1} style={{ "--letters": m.headline.length } as CSSProperties}>{m.headline}</h2>
          <div className="lead">
            <p>{m.story}</p>
            <a href={reportUrl(m)} target="_blank" rel="noreferrer">Read the council’s full report</a>
          </div>
          <section className="decision" aria-label="Next decision">
            <h3>Next decision</h3>
            <p className="ask">{m.next.ask}</p>
            <p><b>{DECIDES[m.next.who]}.</b> {m.next.when}</p>
            {after && <p className="then">What came next: <Link to={`/news/${editionId(after)}`}>{after.headline}</Link></p>}
          </section>
        </article>

        {n && <section className="figures" aria-label="Bets and money">
          {n.since.length > 0 && <div>
            <h3>Bets decided since the last meeting</h3>
            <ul className="scores">{n.since.map((x) => (
              <li key={x.engine + x.id}><p className="score">{x.match}</p><p>Engine {x.engine}, {x.pick}<b>{x.outcome === "void" ? "refunded" : money(x.profit ?? 0, true)}</b></p></li>))}</ul>
          </div>}
          <div className="purse">
            <h3>Won or lost {after ? "until then" : "so far"}</h3>
            <dl><dt>Engine A</dt><dd>{money(n.a, true)}</dd><dt>Engine B</dt><dd>{money(n.b, true)}</dd></dl>
          </div>
        </section>}

        {!after && waiting.length > 0 && <section className="waiting">
          <h3>Waiting for your answer</h3>
          <ul>{waiting.map((w) => <li key={w.ask}><p className="ask">{w.ask}</p><p>{w.why}{w.since && ` Open since ${dateText(w.since).replace(" ", "\u00a0")}.`}</p></li>)}</ul>
          <p className="how">Tell Claude your answer in the chat.</p>
        </section>}

        {days.length > 0 && <section className="earlier">
          <h3>Earlier meetings</h3>
          {(all ? days : days.slice(0, DAYS)).map((d) => (
            <div className="day" key={d.day}>
              <h4>{d.day}</h4>
              <ul>{d.meetings.map((x) => <li key={x.at} className={x.main ? "big" : undefined}><time dateTime={x.at}>{timeText(x.at)}</time><Link to={`/news/${editionId(x)}`}>{x.headline}</Link></li>)}</ul>
            </div>))}
          {!all && days.length > DAYS && <button type="button" onClick={() => setAll(true)}>Show all {meetings.length - i - 1} earlier meetings</button>}
        </section>}
      </main>
    </Pitch>
  );
}
