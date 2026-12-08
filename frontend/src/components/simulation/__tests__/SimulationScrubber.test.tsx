import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PanelCard } from "../PanelCard";
import { SimulationScrubber } from "../SimulationScrubber";
import { SIM, panel } from "./fixture";

describe("SimulationScrubber", () => {
  it("shows the simulated time and jumps to a clicked frame", () => {
    const onPick = vi.fn();
    render(<SimulationScrubber sim={SIM} current={1} playing={false} onPick={onPick} onToggle={() => {}} />);
    expect(screen.getByTestId("sim-as-of").textContent).toBe("Week 1, day 3 (simulated)");
    expect(screen.getByText("Frame 2 of 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Week 4, day 5/ }));
    expect(onPick).toHaveBeenCalledWith(2);
  });

  it("steps with the arrow keys and toggles play with space", () => {
    const onPick = vi.fn();
    const onToggle = vi.fn();
    render(<SimulationScrubber sim={SIM} current={1} playing={false} onPick={onPick} onToggle={onToggle} />);
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: " " });
    expect(onPick.mock.calls).toEqual([[2], [0]]);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });
});

describe("PanelCard", () => {
  it("labels provenance and links the live object and the data", () => {
    render(<PanelCard panel={panel()} />);
    expect(screen.getByText("simulated").getAttribute("data-provenance")).toBe("simulated");
    expect(screen.getByRole("link", { name: /Open the monitor/ }).getAttribute("href"))
      .toBe("https://labs.example/monitor/");
    expect(screen.getByRole("link", { name: /Data/ })).toBeTruthy();
    expect(screen.getByAltText("Monitor (desktop capture)")).toBeTruthy();
    expect(screen.getByAltText("Monitor (phone capture)")).toBeTruthy();
  });

  it("shows an unlabelled panel loudly, and says when there is no capture", () => {
    render(<PanelCard panel={panel({ provenance: "unlabelled", image_url: null, phone_image_url: null })} />);
    expect(screen.getByText("no label")).toBeTruthy();
    expect(screen.getByText("No capture for this frame.")).toBeTruthy();
  });
});
