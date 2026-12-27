/** Leave the app for `url`. A function of its own because a test cannot replace a browser's `location`. */
export function leaveFor(url: string): void {
  window.location.href = url;
}
