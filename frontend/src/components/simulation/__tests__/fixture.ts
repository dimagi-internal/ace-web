import type { Simulation, SimulationFrame, SimulationPanel } from "@/api/simulations";

/** A panel as the server sends it. The default is a v2 panel; pass
 *  `{links: [v1Link], snapshot: null}` for a v1 one. */
export function panel(over: Partial<SimulationPanel> = {}): SimulationPanel {
  return {
    surface: "monitor", title: "Monitor", provenance: "simulated", provenance_note: "",
    image_url: "/img/monitor.png", phone_image_url: "/img/monitor.phone.png", data_url: "/img/monitor.json",
    links: [{
      label: "Open the monitor", url: "https://labs.example/monitor/", provenance: "synthetic",
      access: "Labs users in program 10242", status: "login_required", note: null,
      checked_at: "2026-12-09T01:00:00Z",
    }],
    snapshot: {
      url: "https://labs.example/workflow/77/?run=1000123", kind: "workflow_run",
      label: "Saved run 1000123", taken_at: "2026-12-09T01:20:00Z",
    },
    caption: "4 of 207 visited", captured_at: "", capture_note: "", highlights: [],
    ...over,
  };
}

/** A v1 link: the server reports provenance `unlabelled` and nulls. */
export const V1_LINK = {
  label: "Open the plan", url: "https://labs.example/plan/13567/", provenance: "unlabelled" as const,
  access: null, status: null, note: null, checked_at: null,
};

function frame(over: Partial<SimulationFrame> & Pick<SimulationFrame, "index" | "dir" | "as_of" | "as_of_label" | "day" | "label">): SimulationFrame {
  return {
    summary: "", missing: false, event_seqs: [], panels: [], taken_at: null, numbers: [], changes: [],
    ...over,
  };
}

export const SIM: Simulation = {
  id: "rutf-followup-4wk", opp: "rutf-followup-survey", opp_display_name: "RUTF follow-up survey",
  title: "RUTF follow-up: four weeks",
  summary: "", period: { start: "week 0", weeks: 4 }, surfaces: ["study", "monitor"],
  frame_count: 3, updated_at: null, period_days: 35,
  links: [
    { group: "Labs", label: "Follow-up study plan 13994", url: "https://labs.example/plan/13994/",
      provenance: "synthetic", access: "Labs users in program 10242", status: "ok", note: null,
      checked_at: null },
    { group: "Connect", label: "Opportunity 2554", url: "https://connect.example/opp/2554/",
      provenance: "real", access: null, status: "needs_access", note: null, checked_at: null },
  ],
  frames: [
    frame({ index: 0, dir: "00-setup", as_of: "W0 D1", as_of_label: "Week 0, day 1 (simulated)", day: 1,
      label: "Study drawn", event_seqs: [0],
      panels: [panel({ surface: "study", title: "Study plan", provenance: "synthetic", phone_image_url: null,
        links: [V1_LINK], snapshot: null, data_url: null })] }),
    frame({ index: 1, dir: "01-award", as_of: "W1 D3", as_of_label: "Week 1, day 3 (simulated)", day: 10,
      label: "Award", event_seqs: [1], taken_at: "2026-12-09T01:23:45Z",
      numbers: [{ label: "Visited", value: "106 of 207" }, { label: "Refused", value: null }],
      changes: [{ surface: "monitor", text: "Monitor switched on", provenance: "simulated" }],
      panels: [panel({ surface: "study", title: "Study plan", provenance: "real",
        snapshot: null }), panel()] }),
    frame({ index: 2, dir: "02-end", as_of: "W4 D5", as_of_label: "Week 4, day 5 (simulated)", day: 33,
      label: "Month end",
      panels: [panel({ provenance: "unlabelled" })] }),
  ],
  events: [
    { seq: 0, at: "W0 D1", at_label: "Week 0, day 1 (simulated)", day: 1, surface: "study",
      text: "Quarter drawn", provenance: "synthetic", frame: "", frame_index: 0 },
    { seq: 1, at: "W1 D2", at_label: "Week 1, day 2 (simulated)", day: 9, surface: "solicitation",
      text: "4 firms responded", provenance: "simulated", frame: "", frame_index: 1 },
    { seq: 2, at: "soon", at_label: "soon", day: null, surface: "study",
      text: "Unplaced", provenance: "real", frame: "", frame_index: null },
    // On frame 1's own day: belongs to frame 1, not frame 2 ("up to this one").
    { seq: 3, at: "W1 D3", at_label: "Week 1, day 3 (simulated)", day: 10, surface: "monitor",
      text: "Monitor configured", provenance: "simulated", frame: "", frame_index: 1 },
    // Pinned to frame 0 though its time is later.
    { seq: 4, at: "W3", at_label: "Week 3 (simulated)", day: 21, surface: "study",
      text: "Pinned note", provenance: "real", frame: "00-setup", frame_index: 0 },
  ],
};
