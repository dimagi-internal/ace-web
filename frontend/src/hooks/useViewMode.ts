import { useSearchParams } from "react-router-dom";
import { VIEW_KINDS, type ViewKind } from "../components/views/ViewSwitcher";
import { trackEvent } from "../lib/uiAnalytics";

/**
 * URL-state-driven tab selection, generic over the tab key.
 *
 * Replace-history on change so the back button navigates between
 * filters, not between tabs (matches Notion / Linear UX). Selecting the
 * default tab drops the param entirely, which keeps the canonical URL —
 * the one a partner is handed — clean.
 */
export function useUrlTab<K extends string>({
  param,
  valid,
  defaultTab,
}: {
  param: string;
  valid: readonly K[];
  defaultTab: K;
}): { tab: K; setTab: (k: K) => void } {
  const [params, setParams] = useSearchParams();
  const raw = params.get(param);
  const tab = raw && (valid as readonly string[]).includes(raw) ? (raw as K) : defaultTab;
  const setTab = (k: K) => {
    const next = new URLSearchParams(params);
    if (k === defaultTab) {
      next.delete(param);
    } else {
      next.set(param, k);
    }
    setParams(next, { replace: true });
  };
  return { tab, setTab };
}

/**
 * The Workbench's view mode. Lives in `?view=`. Default is whichever
 * the caller declares per surface (Hierarchy on /opps; Flow on
 * /opps/<slug> when the run-graph endpoint ships).
 */
export function useViewMode(defaultView: ViewKind = "hierarchy") {
  const { tab, setTab } = useUrlTab<ViewKind>({
    param: "view",
    valid: VIEW_KINDS,
    defaultTab: defaultView,
  });
  // A tab lives in `?view=`, which page views never carry: the switch is its own event
  // (the tab's fixed name only — docs/architecture/analytics.md).
  const setView = (k: ViewKind) => {
    if (k !== tab) trackEvent("view-switch", { view: k });
    setTab(k);
  };
  return { view: tab, setView };
}
