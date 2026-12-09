import { useSearchParams } from "react-router-dom";

import Strategies from "@/pages/Strategies";
import StocksTab from "@/pages/lab/StocksTab";
import { Segments } from "@/pages/portfolio/shared";

const TABS = ["stocks", "markets"] as const;
type Tab = (typeof TABS)[number];
const TAB_LABEL: Record<Tab, string> = { stocks: "Stocks", markets: "Prediction markets" };

/**
 * Strategy Lab (Kevin, 2026-12-08): the Ideas page and the Strategies page in one, so every test the hub
 * runs sits in one place. Prediction markets is the old Strategies page unchanged; Stocks is the stock
 * board (docs/superpowers/specs/2026-12-08-strategy-lab-stocks-design.md).
 */
export default function StrategyLab() {
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get("tab") === "markets" ? "markets" : "stocks";
  const pick = (t: Tab) => {
    const next = new URLSearchParams(params);
    next.set("tab", t);
    setParams(next, { replace: true });
  };
  return (
    <div className="mx-auto max-w-7xl px-4 py-3 sm:py-5 md:px-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-bold tracking-tight text-white sm:text-2xl">Strategy Lab</h1>
        <Segments label="Strategy Lab tab" options={TABS} value={tab} onChange={pick} render={(t) => TAB_LABEL[t]} />
      </div>
      <div className="mt-2">{tab === "markets" ? <Strategies embedded /> : <StocksTab />}</div>
    </div>
  );
}
