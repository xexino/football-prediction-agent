import { useCallback, useEffect, useState } from "react";
import { type HumanBet, readBets } from "../lib/human";

const KEY = "fil.human-bets.v1";
const load = (): HumanBet[] => { try { return readBets(localStorage.getItem(KEY)); } catch { return []; } };

/** The owner's bets, kept in this browser. `change` works on what is stored now, so a second open tab is not overwritten. */
export function useHumanBets() {
  const [bets, setBets] = useState<HumanBet[]>(load);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const on = (e: StorageEvent) => { if (e.key === KEY || e.key === null) setBets(load()); };
    window.addEventListener("storage", on);
    return () => window.removeEventListener("storage", on);
  }, []);
  const change = useCallback((f: (now: HumanBet[]) => HumanBet[]) => {
    const next = f(load());
    try { localStorage.setItem(KEY, JSON.stringify(next)); setBets(next); setFailed(false); } catch { setFailed(true); }
  }, []);
  return { bets, change, failed };
}
