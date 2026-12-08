import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./app/App";
import { initializeAppearance } from "./app/appearanceStartup";

initializeAppearance();
const root = document.getElementById("root");
if (root === null) throw new Error("Missing application root");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
