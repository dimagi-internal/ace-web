import React from "react";
import ReactDOM from "react-dom/client";
import { RouterProvider } from "react-router-dom";
import { router } from "./router";
import { loadUiAnalytics, trackRouter } from "./lib/uiAnalytics";
import "./styles/globals.css";

// UI analytics (docs/architecture/analytics.md): off unless /api/auth/me returns a config.
trackRouter(router);
void loadUiAnalytics(import.meta.env.BASE_URL || "/");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>,
);
