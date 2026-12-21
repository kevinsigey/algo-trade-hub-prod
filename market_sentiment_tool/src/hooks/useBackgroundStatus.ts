import { useEffect, useState } from "react";

import { buildApiUrl } from "@/lib/api";

export interface BackgroundCheck { key: string; label: string; down: boolean; since: number | null; quiet?: boolean; detail?: string }
export interface BackgroundEvent { key: string; label: string; start: number; end: number; detail?: string }
export interface BackgroundStatus { built_at: number | null; checks: BackgroundCheck[]; events: BackgroundEvent[] }

const POLL_MS = 60_000;
/** The checker writes every minute; older than this and it has stopped, so its all-clear means nothing. */
const STALE_S = 300;

export const NO_CHECKER: BackgroundCheck = { key: "checker", label: "The background checker", down: true, since: null };
export const NO_SERVER: BackgroundCheck = { key: "server", label: "The trade hub server", down: true, since: null };

/** What is broken now, worst first. A silent or stopped checker is itself a fault, never an all-clear. */
export function faults(status: BackgroundStatus, nowMs = Date.now()): BackgroundCheck[] {
  const down = status.checks.filter((c) => c.down);
  const stale = status.built_at == null || nowMs / 1000 - status.built_at > STALE_S;
  return stale ? [{ ...NO_CHECKER, since: status.built_at }] : down;
}

/** The host's background checks, re-read each minute. `down` is null until the first answer.
 * `full` adds the error text (admin only); without a session it falls back to the public read. */
export function useBackgroundStatus(full = false) {
  const [status, setStatus] = useState<BackgroundStatus | null>(null);
  const [down, setDown] = useState<BackgroundCheck[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    let misses = 0;
    const read = async (path: string, token?: string | null) => {
      const r = await fetch(buildApiUrl(path), token ? { headers: { Authorization: `Bearer ${token}` } } : undefined);
      const body = r.ok ? await r.json() : null;
      if (!Array.isArray(body?.checks)) throw new Error(`status ${r.status}`);
      return body as BackgroundStatus;
    };
    const load = async () => {
      try {
        const token = full ? await (await import("@/components/RequireAdmin")).sessionToken() : null;
        const next = token
          ? await read("/api/background-status/full", token).catch(() => read("/api/background-status"))
          : await read("/api/background-status");
        misses = 0;
        if (!cancelled) { setStatus(next); setDown(faults(next)); }
      } catch {
        misses += 1;  // one miss is a blip or a deploy
        if (!cancelled && misses >= 3) setDown([NO_SERVER]);
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [full]);

  return { status, down };
}
