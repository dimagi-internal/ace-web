import { Link, useLocation } from "react-router-dom";
import { PresenceBadge, pageKeyFor, usePresence } from "canopy-ui/presence";

import { UserMenu } from "@/components/UserMenu";
import { WorkspaceSwitcher } from "@/components/WorkspaceSwitcher";
import { useWorkspace } from "@/hooks/useWorkspace";
import { cn } from "@/lib/utils";
import { wsUrl } from "@/lib/wsUrl";
import { acePresenceRules } from "@/presence/routes";
import { usePresenceReconnectNonce } from "@/presence/usePresenceReconnectNonce";

const WORKSPACE_NAV = [
  { label: "Activity", subPath: "activity" },
  { label: "Opps", subPath: "opps" },
  { label: "Sessions", subPath: "sessions" },
  { label: "Chat", subPath: "chat" },
  { label: "Videos", subPath: "videos" },
  { label: "Simulations", subPath: "simulations", workspaceOnly: true },
  // The workspace's settings: members, roles, invites, Drive folder,
  // default tenancy, audit log. Only reachable inside a workspace, so it
  // has no bare-path fallback.
  { label: "Settings", subPath: "workspace-settings", workspaceOnly: true },
];

// One presence socket per tab, mounted here (TopNav persists across
// navigation via App.tsx's Outlet, so it's the right layout-level home for
// it) so the socket persists across route changes rather than churning a
// new handshake on every click — `usePresence` re-keys the existing
// connection on pathname change instead of reconnecting.
//
// Split into its own component and keyed by `presenceReconnectNonce` below:
// the `PresenceConsumer` only re-reads the user's visibility preference on
// `presence.enter` (i.e. the next navigation) — see
// `apps/presence/consumers.py`. A user who just opted out in Settings would
// otherwise stay visible in every already-open tab until it happened to
// navigate. Bumping the key forces React to unmount this subtree (closing
// the socket in `usePresence`'s cleanup) and mount a fresh one, which
// reconnects and sends a brand-new `presence.enter` under the just-saved
// preference. See `usePresenceReconnectNonce` for the mechanism.
// Belt and braces around route resolution. `pageKeyFor` runs during
// render, and this component is mounted ABOVE the router's `<Outlet/>` in
// an SPA with no `errorElement` anywhere — so ANY throw from a route rule
// (a malformed percent-escape reaching a decode, a future rule with a bad
// assumption) blanks the entire app with no navigation left to escape it,
// instead of letting the page render its own not-found. `safeDecode` in
// `presence/routes.ts` fixes the one known instance; this makes the whole
// class of failure non-fatal: no badge is always better than no app.
function resolvePresenceLocation(pathname: string) {
  try {
    return pageKeyFor("ace", pathname, acePresenceRules);
  } catch {
    return null;
  }
}

function PresenceHeaderBadge() {
  const { pathname } = useLocation();
  const location = resolvePresenceLocation(pathname);
  const { viewers } = usePresence({ url: wsUrl("ws/presence/"), location });
  return <PresenceBadge viewers={viewers} />;
}

export function TopNav() {
  const { pathname } = useLocation();
  const { current, all } = useWorkspace();
  const presenceReconnectNonce = usePresenceReconnectNonce();

  // Prefer the URL's workspace; fall back to the user's first one for
  // legacy paths (so the nav links remain useful even on /settings etc.).
  const slug = current?.slug ?? all[0]?.slug;

  return (
    // At phone width the links scroll inside their own strip, so the bar
    // never widens the page (it used to push a 390px page out to ~750px).
    <nav className="flex min-w-0 max-w-full items-center gap-3 border-b border-border bg-card px-3 py-2 text-sm sm:px-4">
      <Link
        to={slug ? `/w/${slug}/opps` : "/welcome"}
        className="shrink-0 font-semibold text-foreground"
        title="ACE Workbench — agentic CRISPR-Connect orchestration"
      >
        ACE
      </Link>

      {/* Workspace-scoped nav. The opp/page name in the body dominates
          the header — workspace switcher lives in the right cluster
          since for most users it's near-static. */}
      <div
        data-testid="topnav-links"
        className="flex min-w-0 flex-1 items-center gap-4 overflow-x-auto whitespace-nowrap [scrollbar-width:none] sm:flex-none sm:overflow-visible"
      >
        {WORKSPACE_NAV.filter((item) => slug || !item.workspaceOnly).map((item) => {
          const target = slug ? `/w/${slug}/${item.subPath}` : `/${item.subPath}`;
          const isActive = pathname.includes(`/${item.subPath}`);
          return (
            <Link
              key={item.subPath}
              to={target}
              className={cn(
                "flex shrink-0 items-center gap-1.5 text-muted-foreground hover:text-foreground",
                isActive && "text-foreground font-medium",
              )}
            >
              <span>{item.label}</span>
            </Link>
          );
        })}
      </div>

      {/* Utility cluster, right-aligned. System Overview lives in the
          account menu (UserMenu) now — it's a global destination, not a
          workspace page, so it doesn't belong inline with the nav. */}
      <div className="ml-auto flex shrink-0 items-center gap-2 sm:gap-4">
        <PresenceHeaderBadge key={presenceReconnectNonce} />
        <WorkspaceSwitcher />
        <UserMenu />
      </div>
    </nav>
  );
}
