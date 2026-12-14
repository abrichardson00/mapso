/**
 * Light/dark, shared with the docs site.
 *
 * The docs build (scripts/build_docs.py) exports this view to `{site}/studio/{name}/`, on
 * the same origin as the Zensical docs, so both read one localStorage entry: Zensical's
 * palette choice, stored under `{site root path}.__palette` as `{index, color: {scheme}}`
 * (index 0 light / "default", 1 dark / "slate" - the order of zensical.toml's palettes).
 * Toggling here writes it back, so the docs open in the scheme chosen here and vice versa.
 * With nothing stored (or in Studio's live editor, a different path) the system
 * preference decides, as it does for the docs.
 *
 * Applying a scheme sets marimo's `.dark` class (its output styles key on it), the root's
 * `color-scheme` (marimo's tokens use light-dark()), and tokens.css's dark brand values.
 */

export type Scheme = "light" | "dark";

/** Where the docs site's root is, relative to this view's page. */
const SITE_ROOT_FROM_VIEW = "../../";

const paletteKey = (): string =>
  `${new URL(SITE_ROOT_FROM_VIEW, globalThis.location.href).pathname}.__palette`;

const systemScheme = (): Scheme =>
  globalThis.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";

const storedScheme = (): Scheme | null => {
  try {
    const palette = JSON.parse(globalThis.localStorage.getItem(paletteKey()) ?? "null");
    if (palette?.color?.scheme === "slate") return "dark";
    if (palette?.color?.scheme === "default") return "light";
  } catch {
    // no storage (privacy mode) or a value we don't understand: fall through
  }
  return null;
};

export const currentScheme = (): Scheme => storedScheme() ?? systemScheme();

export const applyScheme = (scheme: Scheme): void => {
  const root = document.documentElement;
  root.classList.toggle("dark", scheme === "dark");
  root.classList.toggle("dark-theme", scheme === "dark");
  root.style.colorScheme = scheme;
  root.dataset.scheme = scheme;
  globalThis.dispatchEvent(new CustomEvent("mapso-scheme", { detail: scheme }));
};

/** Choose a scheme here, and remember it for the docs site too. */
export const setScheme = (scheme: Scheme): void => {
  const dark = scheme === "dark";
  try {
    globalThis.localStorage.setItem(
      paletteKey(),
      JSON.stringify({
        index: dark ? 1 : 0,
        color: {
          media: dark ? "(prefers-color-scheme: dark)" : "(prefers-color-scheme: light)",
          scheme: dark ? "slate" : "default",
        },
      }),
    );
  } catch {
    // not remembered, but still applied
  }
  applyScheme(scheme);
};

/** Apply the current scheme now and follow changes: another tab of the docs, or the OS. */
export const followDocsScheme = (): void => {
  applyScheme(currentScheme());
  globalThis.addEventListener("storage", (event) => {
    if (event.key === paletteKey()) applyScheme(currentScheme());
  });
  globalThis.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (storedScheme() === null) applyScheme(systemScheme());
  });
};
