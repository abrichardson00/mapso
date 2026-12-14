import { createRoot } from "react-dom/client";

import { App } from "./App.tsx";
import { followDocsScheme } from "./lib/theme.ts";
import "./style.css";

// before the first render, so the page never flashes the other scheme
followDocsScheme();

const root = document.getElementById("app-shell");

if (root === null) {
  throw new Error("React view requires #app-shell");
}

createRoot(root).render(<App />);
