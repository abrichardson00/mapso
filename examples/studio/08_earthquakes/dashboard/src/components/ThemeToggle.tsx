// @deno-types="npm:@types/react@19.3.0"
import { useEffect, useState } from "react";
import { currentScheme, type Scheme, setScheme } from "../lib/theme.ts";

/** A light/dark switch that the docs site remembers too (see lib/theme.ts). */
export const ThemeToggle = () => {
  const [scheme, setLocal] = useState<Scheme>(currentScheme);
  useEffect(() => {
    const follow = (event: Event) => setLocal((event as CustomEvent<Scheme>).detail);
    globalThis.addEventListener("mapso-scheme", follow);
    return () => globalThis.removeEventListener("mapso-scheme", follow);
  }, []);
  const next: Scheme = scheme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      className="button"
      onClick={() => setScheme(next)}
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
    >
      {scheme === "dark" ? "☀" : "☾"}
    </button>
  );
};
