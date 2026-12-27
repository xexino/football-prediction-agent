import { type ReactNode, useEffect } from "react";
import { Link, NavLink } from "react-router-dom";
import "@fontsource-variable/sofia-sans/index.css";
import "@fontsource-variable/sofia-sans-extra-condensed/index.css";
import "./pitch.css";

const minutes = (iso: string) => Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 6e4));
const age = (iso: string) => { const m = minutes(iso); return m < 2 ? "just now" : m < 90 ? `${m} minutes ago` : `${Math.round(m / 60)} hours ago`; };

/** Frame shared by the simple pages. `bare`: the page prints its own title. */
export function Pitch({ title, updated, bare, children }: { title: string; updated?: string; bare?: boolean; children: ReactNode }) {
  useEffect(() => { const t = document.title; document.title = title; return () => { document.title = t; }; }, [title]);
  return (
    <div className="bets">
      <header>
        <nav aria-label="Pages">
          <NavLink to="/" end>Engine bets</NavLink><NavLink to="/play">Place a bet</NavLink><NavLink to="/versus">You vs engines</NavLink><NavLink to="/news">Council news</NavLink>
          <NavLink to="/my-view" className="more">Full dashboard</NavLink>
        </nav>
        {!bare && <h1>{title}</h1>}
        {!bare && <p>Virtual money only.{updated && ` Updated ${age(updated)}.`}</p>}
      </header>
      {children}
      <footer>{bare && "Virtual money only. "}Times are Italian time. <Link to="/my-view" className="more">Full dashboard</Link></footer>
    </div>
  );
}
