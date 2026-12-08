import type { Simulation, SimulationPanel } from "@/api/simulations";

export function panel(over: Partial<SimulationPanel> = {}): SimulationPanel {
  return {
    surface: "monitor", title: "Monitor", provenance: "simulated", provenance_note: "",
    image_url: "/img/monitor.png", phone_image_url: "/img/monitor.phone.png", data_url: "/img/monitor.json",
    links: [{ label: "Open the monitor", url: "https://labs.example/monitor/" }],
    caption: "4 of 207 visited", captured_at: "", capture_note: "", highlights: [],
    ...over,
  };
}

export const SIM: Simulation = {
  id: "rutf-followup-4wk", opp: "rutf-followup-survey", title: "RUTF follow-up: four weeks",
  summary: "", period: { start: "week 0", weeks: 4 }, surfaces: ["study", "monitor"],
  frame_count: 3, updated_at: null, period_days: 35,
  frames: [
    { index: 0, dir: "00-setup", as_of: "W0 D1", as_of_label: "Week 0, day 1 (simulated)", day: 1,
      label: "Study drawn", summary: "", missing: false, event_seqs: [0],
      panels: [panel({ surface: "study", title: "Study plan", provenance: "synthetic", phone_image_url: null })] },
    { index: 1, dir: "01-award", as_of: "W1 D3", as_of_label: "Week 1, day 3 (simulated)", day: 10,
      label: "Award", summary: "", missing: false, event_seqs: [1],
      panels: [panel({ surface: "study", title: "Study plan", provenance: "real" }), panel()] },
    { index: 2, dir: "02-end", as_of: "W4 D5", as_of_label: "Week 4, day 5 (simulated)", day: 33,
      label: "Month end", summary: "", missing: false, event_seqs: [],
      panels: [panel({ provenance: "unlabelled" })] },
  ],
  events: [
    { seq: 0, at: "W0 D1", at_label: "Week 0, day 1 (simulated)", day: 1, surface: "study",
      text: "Quarter drawn", provenance: "synthetic", frame_index: 0 },
    { seq: 1, at: "W1 D2", at_label: "Week 1, day 2 (simulated)", day: 9, surface: "solicitation",
      text: "4 firms responded", provenance: "simulated", frame_index: 1 },
    { seq: 2, at: "soon", at_label: "soon", day: null, surface: "study",
      text: "Unplaced", provenance: "real", frame_index: null },
  ],
};
