const KEY = "quarry.theme";

/**
 * Runs inline in <head>, before the first paint, so a saved theme never flashes the wrong one.
 * Without a saved choice there is no attribute and the CSS follows the system.
 */
export const THEME_SCRIPT = `try{var t=localStorage.getItem("${KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

/** Switch between light and dark and remember the choice in this browser. */
export function toggleTheme(): void {
  const root = document.documentElement;
  const current = root.dataset.theme ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = current === "dark" ? "light" : "dark";
  // No transitions during the switch: controls would fade while the page behind them changes at once.
  root.style.setProperty("--transition", "0s");
  root.dataset.theme = next;
  void getComputedStyle(document.body).color; // apply the new colours before transitions come back
  root.style.removeProperty("--transition");
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // storage blocked: the choice lasts until the page is reloaded
  }
}
