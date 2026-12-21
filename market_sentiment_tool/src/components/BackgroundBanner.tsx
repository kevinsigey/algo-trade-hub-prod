import { AlertTriangle } from "lucide-react";
import { Link } from "react-router-dom";

import type { BackgroundCheck } from "@/hooks/useBackgroundStatus";
import { ct } from "@/lib/paperPortfolio";

/** One red line above every page while something that matters now is broken: what, why, and what it means.
 * It says it all itself, because the Health page needs a login and the login needs the database. */
export function BackgroundBanner({ down }: { down: BackgroundCheck[] | null }) {
  const [first, ...rest] = (down ?? []).filter((c) => !c.job);  // a failed job shows on Health and its menu badge
  if (!first) return null;
  return (
    <Link to="/health" role="alert"
          className="flex items-center justify-center gap-2 border-b border-rose-500/40 bg-rose-500/15 px-4 py-2 text-sm text-rose-100 hover:bg-rose-500/25">
      <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>
        <strong className="font-semibold">{first.label}{first.cause ? `: ${first.cause}` : " is down"}.</strong>{" "}
        {first.means}{" "}
        <span className="text-rose-200/80">
          {first.since ? `Since ${ct(new Date(first.since * 1000).toISOString())}.` : ""}
          {rest.length > 0 ? ` ${rest.length} more on Health.` : ""}
        </span>
      </span>
    </Link>
  );
}
