import { Navigate, createBrowserRouter } from "react-router-dom";

import { App } from "./App";
import { PublicLayout } from "./components/PublicLayout";
import { WorkspaceAccessGate } from "./components/workspaces/WorkspaceAccessGate";
import { CanopyChatRoutePage } from "./pages/ChatPage";
import { ChatRedirectPage, LegacyChatSlugRedirect } from "./pages/ChatRedirectPage";
import InviteAcceptPage from "./pages/InviteAcceptPage";
import MediaLibraryPage from "./pages/MediaLibraryPage";
import { NoWorkspaceRedirect } from "./pages/NoWorkspaceRedirect";
import TemplateEditorPage from "./pages/TemplateEditorPage";
import TemplatesPage from "./pages/TemplatesPage";
import OppComparePage from "./pages/OppComparePage";
import OppListPage from "./pages/OppListPage";
import OppSummaryPage from "./pages/OppSummaryPage";
import PublicSimulationPage from "./pages/PublicSimulationPage";
import OppRunPage from "./pages/OppRunPage";
import RunComparePage from "./pages/RunComparePage";
import { SessionStructurePage } from "./pages/SessionStructurePage";
import SessionsPage from "./pages/SessionsPage";
import SettingsPage from "./pages/SettingsPage";
import SimulationListPage from "./pages/SimulationListPage";
import SimulationRedirectPage from "./pages/SimulationRedirectPage";
import SimulationWorkbenchPage from "./pages/SimulationWorkbenchPage";
import SystemPage from "./pages/SystemPage";
import UnscopedOppLinkPage from "./pages/UnscopedOppLinkPage";
import VideoExplorerPage from "./pages/VideoExplorerPage";
import ArchivedRunsPage from "./pages/ArchivedRunsPage";
import VideosListPage from "./pages/VideosListPage";
import WelcomePage from "./pages/WelcomePage";
import WorkspaceActivityPage from "./pages/WorkspaceActivityPage";
import WorkspaceSettingsPage from "./pages/WorkspaceSettingsPage";

// A route that only redirects is never a page view (lib/uiAnalytics.ts): the page it
// lands on is. Mark every redirect stub with this handle.
const REDIRECT = { analytics: "redirect" } as const;

export const router = createBrowserRouter(
  [
    // Public, unauthenticated routes (no TopNav — those make authed API
    // calls that would bounce anonymous viewers to /auth/login).
    {
      element: <PublicLayout />,
      children: [
        {
          path: "/opps/:workspace/:slug/runs/:runId/summary",
          element: <OppSummaryPage />,
        },
        // A simulation's opt-in read-only share link.
        { path: "/sims/:token", element: <PublicSimulationPage /> },
      ],
    },
    {
      path: "/",
      element: <App />,
      children: [
        // Workspace-scoped surface
        {
          path: "w/:workspaceSlug",
          // Non-members get the no-access page (with their pending invite,
          // if any) instead of each page's not-found copy — #911.
          element: <WorkspaceAccessGate />,
          children: [
            { index: true, handle: REDIRECT, element: <Navigate to="opps" replace /> },
            { path: "activity", element: <WorkspaceActivityPage /> },
            { path: "opps", element: <OppListPage /> },
            { path: "archive", element: <ArchivedRunsPage /> },
            {
              path: "opps/compare/:slugA/:slugB",
              element: <OppComparePage />,
            },
            { path: "opps/:slug/compare", element: <RunComparePage /> },
            { path: "opps/:slug", element: <OppRunPage /> },
            { path: "opps/:slug/runs/:runId", element: <OppRunPage /> },
            // Step deep links open the step's detail inside Phases. The
            // run-less form resolves to the latest run (for links that know
            // the step but not the run, e.g. the activity timeline).
            {
              path: "opps/:slug/runs/:runId/steps/:skill",
              element: <OppRunPage />,
            },
            { path: "opps/:slug/steps/:skill", element: <OppRunPage /> },
            // A time-based simulation, inside the opp's workbench.
            { path: "opps/:slug/simulations/:simId", element: <SimulationWorkbenchPage /> },
            { path: "sessions", element: <SessionsPage /> },
            { path: "simulations", element: <SimulationListPage /> },
            // The standalone viewer is retired: its address resolves the
            // simulation's opp and redirects into the opp's workbench.
            { path: "simulations/:simId", handle: REDIRECT, element: <SimulationRedirectPage /> },
            { path: "videos", element: <VideosListPage /> },
            { path: "videos/library", element: <MediaLibraryPage /> },
            { path: "videos/templates", element: <TemplatesPage /> },
            { path: "videos/templates/:templateId", element: <TemplateEditorPage /> },
            { path: "videos/:programSlug", element: <VideoExplorerPage /> },
            {
              path: "videos/:programSlug/runs/:runId",
              element: <VideoExplorerPage />,
            },
            { path: "chat", handle: REDIRECT, element: <ChatRedirectPage /> },
            { path: "chat/c/:canopyId", element: <CanopyChatRoutePage /> },
            // The interactive ace-web-native chat page at this exact shape
            // (`/chat/:slug`, no further sub-path) is retired — canopy chat
            // is the chat now. Redirect to chat home rather than 404.
            // `/chat/:slug/structure` below is a DIFFERENT, still-live route
            // (a read-only transcript view) and must stay registered before
            // this bare fallback would ever shadow it — react-router ranks
            // by segment count, not array order, so the two can't collide,
            // but keeping the more specific route visually first avoids any
            // doubt.
            { path: "chat/:slug/structure", element: <SessionStructurePage /> },
            { path: "chat/:slug", handle: REDIRECT, element: <LegacyChatSlugRedirect /> },
            { path: "workspace-settings", element: <WorkspaceSettingsPage /> },
          ],
        },

        // User-level (workspace-agnostic)
        { path: "welcome", element: <WelcomePage /> },
        { path: "invite/:token", element: <InviteAcceptPage /> },
        { path: "settings", element: <SettingsPage /> },
        { path: "system", element: <SystemPage /> },

        // Legacy redirects: bare /opps, /sessions, /chat — resolve to the
        // user's first workspace (or /welcome if none). Deep links with
        // a slug substitute the slug into the redirect. NOT /opps/:slug:
        // an opp's workspace can't be guessed (two workspaces can hold the
        // same slug), so that link says so instead of picking one.
        { index: true, handle: REDIRECT, element: <NoWorkspaceRedirect subPath="opps" /> },
        { path: "opps", handle: REDIRECT, element: <NoWorkspaceRedirect subPath="opps" /> },
        { path: "opps/:slug", element: <UnscopedOppLinkPage /> },
        { path: "sessions", handle: REDIRECT, element: <NoWorkspaceRedirect subPath="sessions" /> },
        { path: "chat", handle: REDIRECT, element: <NoWorkspaceRedirect subPath="chat" /> },
        { path: "chat/c/:canopyId", handle: REDIRECT, element: <NoWorkspaceRedirect subPath="chat/c/:canopyId" /> },
        { path: "chat/:slug", handle: REDIRECT, element: <NoWorkspaceRedirect subPath="chat/:slug" /> },
      ],
    },
  ],
  { basename: "/ace" },
);
