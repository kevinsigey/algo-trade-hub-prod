import { AlertTriangle } from "lucide-react";
import { Link } from "react-router-dom";

import { useBackgroundStatus } from "@/hooks/useBackgroundStatus";
import { ct } from "@/lib/paperPortfolio";

/** One red line above every page while something behind the site is broken; nothing when all is well.
 * It names the fault itself, because the Health page needs a login and the login needs the database. */
export function BackgroundBanner() {
  const { down } = useBackgroundStatus();
  const [first, ...rest] = (down ?? []).filter((c) => !c.quiet);  // quiet: an old job failure, on Health only
  if (!first) return null;
  return (
    <Link to="/health" role="alert"
          className="flex items-center justify-center gap-2 border-b border-rose-500/40 bg-rose-500/15 px-4 py-2 text-sm font-medium text-rose-100 hover:bg-rose-500/25">
      <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>
        {first.label} is down{first.since ? ` since ${ct(new Date(first.since * 1000).toISOString())}` : ""}
        {rest.length > 0 ? ` · ${rest.length} more` : ""}
      </span>
    </Link>
  );
}
