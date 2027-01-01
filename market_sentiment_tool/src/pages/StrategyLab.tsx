import { useSearchParams } from "react-router-dom";

import Strategies from "@/pages/Strategies";
import PriceMap from "@/pages/lab/PriceMap";
import StocksTab from "@/pages/lab/StocksTab";

const TABS = ["markets", "stocks", "map"] as const;
type Tab = (typeof TABS)[number];
const TAB_LABEL: Record<Tab, string> = { stocks: "Stocks", markets: "Prediction markets", map: "Price map" };

/**
 * Strategy Lab (Kevin, 2026-12-08): the Ideas page and the Strategies page in one, so every test the hub
 * runs sits in one place. Prediction markets is the old Strategies page unchanged; Stocks is the stock
 * board (docs/superpowers/specs/2026-12-08-strategy-lab-stocks-design.md).
 */
export default function StrategyLab() {
  const [params, setParams] = useSearchParams();
  // Opens on Prediction markets (Kevin, 2026-12-08); /ideas and old links land on ?tab=stocks.
  const raw = params.get("tab");
  const tab: Tab = raw === "stocks" || raw === "map" ? raw : "markets";
  const pick = (t: Tab) => {
    const next = new URLSearchParams(params);
    next.set("tab", t);
    setParams(next, { replace: true });
  };
  return (
    <div className="mx-auto max-w-7xl px-4 py-3 sm:py-5 md:px-6">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h1 className="text-xl font-bold tracking-tight text-white sm:text-2xl">Strategy Lab</h1>
        {/* The tab switch sits with the title, in a box, the current tab lit (Kevin, 2026-12-08). */}
        <div role="group" aria-label="Strategy Lab tab" className="flex rounded-lg border border-slate-700 bg-slate-950/60 p-0.5">
          {TABS.map((t) => (
            <button key={t} type="button" aria-pressed={t === tab} onClick={() => pick(t)}
                    className={`rounded-md px-3 py-1 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 ${t === tab ? "bg-slate-700 font-semibold text-white ring-1 ring-emerald-400/60" : "text-slate-400 hover:text-white"}`}>
              {TAB_LABEL[t]}
            </button>
          ))}
        </div>
      </div>
      <div className="mt-2">{tab === "markets" ? <Strategies embedded /> : tab === "stocks" ? <StocksTab /> : <PriceMap />}</div>
    </div>
  );
}
