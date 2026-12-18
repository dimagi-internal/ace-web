import { afterEach, describe, expect, it, vi } from "vitest";

import { signOut } from "../auth";

/** Sign-out is POST-only on the server, so the menu must submit a form carrying
 *  the CSRF token, not navigate with a GET. */
describe("signOut", () => {
  afterEach(() => {
    document.cookie = "csrftoken_ace=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("POSTs a form with the CSRF token to the logout view", () => {
    document.cookie = "csrftoken_ace=tok123; path=/";
    let submitted: HTMLFormElement | null = null;
    vi.spyOn(HTMLFormElement.prototype, "submit").mockImplementation(function (this: HTMLFormElement) {
      submitted = this;
    });
    signOut();
    expect(submitted).not.toBeNull();
    const form = submitted as unknown as HTMLFormElement;
    expect(form.method.toLowerCase()).toBe("post");
    expect(new URL(form.action).pathname).toBe("/ace/auth/logout/");
    const input = form.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]');
    expect(input?.value).toBe("tok123");
  });
});
