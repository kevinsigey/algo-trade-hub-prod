import { useEffect, useState } from "react";

import { sessionToken } from "@/components/RequireAdmin";
import { buildApiUrl } from "@/lib/api";

/** Kevin's on/off switch for the live lane's buying (signed in only — the
 * server refuses anyone else). Off is the lane's saved halt: no new buys
 * from its next pass; open trades still settle. */
export function TradingToggle({ halted, reason }: { halted: boolean; reason: string | null | undefined }) {
  const [on, setOn] = useState(!halted);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // Follow the server only when its report changes; a just-saved flip stays until the next poll agrees.
  useEffect(() => { setOn(!halted); }, [halted]);

  const flip = async () => {
    const next = !on;
    if (next && !window.confirm(
      `Turn auto-trading back on? The live lane will place real-money orders again.${halted && reason && reason !== "paused_by_kevin" ? ` This also clears the stop: ${reason.replace(/_/g, " ")}.` : ""}`,
    )) return;
    setBusy(true); setErr(null);
    try {
      const token = await sessionToken();
      const r = await fetch(buildApiUrl("/api/kalshi-live/trading"), {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ enabled: next }),
      });
      if (!r.ok) throw new Error(r.status === 401 ? "sign in as admin" : `HTTP ${r.status}`);
      const body = (await r.json()) as { enabled: boolean };
      setOn(body.enabled);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="inline-flex items-center gap-2">
      <span className="text-[11px] text-slate-400">Auto-trading</span>
      <button
        type="button" role="switch" aria-checked={on} aria-label="Auto-trading" disabled={busy} onClick={flip}
        title={on ? "On: the live lane places real-money orders. Click to pause." : "Off: no new orders; open trades still settle. Click to turn on."}
        className={`relative h-5 w-9 rounded-full transition-colors disabled:opacity-50 ${on ? "bg-emerald-500" : "bg-slate-700"}`}
      >
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${on ? "left-[1.125rem]" : "left-0.5"}`} />
      </button>
      <span className={`text-[11px] font-medium ${on ? "text-emerald-300" : "text-slate-400"}`}>{busy ? "Saving…" : on ? "On" : "Off"}</span>
      {err && <span className="text-[11px] text-rose-300">{err}</span>}
    </span>
  );
}
