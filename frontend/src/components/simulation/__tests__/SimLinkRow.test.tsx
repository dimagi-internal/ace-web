import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LinkStatusChip, linkStatusChip } from "../SimLinkRow";

describe("link status chips", () => {
  it("names every status the link checker writes", () => {
    const label = (s: string | null) => linkStatusChip(s).label;
    expect(label("ok")).toBe("opens");
    expect(label("needs_access")).toBe("needs access");
    expect(label("login_required")).toBe("sign-in required");
    expect(label("not_found")).toBe("Not found");
    expect(label("forbidden")).toBe("No access");
    expect(label("wrong_page")).toBe("Wrong page");
    expect(label("http_502")).toBe("HTTP 502");
    expect(label("error")).toBe("Error");
    expect(label(null)).toBe("status not recorded");
  });

  it("shows an unknown status neutral and as written", () => {
    expect(linkStatusChip("timed_out")).toEqual({ label: "timed_out", cls: linkStatusChip(null).cls });
    expect(linkStatusChip("wrong_page").cls).toContain("amber");
  });

  it("renders the chip with the raw status kept on the element", () => {
    render(<LinkStatusChip status="http_404" checkedAt="2026-12-10T09:00:00Z" />);
    const chip = screen.getByText("HTTP 404");
    expect(chip.getAttribute("data-link-status")).toBe("http_404");
    expect(chip.getAttribute("title")).toContain("Checked 10 Dec 2026");
  });
});
