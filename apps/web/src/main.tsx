/**
 * Mount point. Deliberately tiny: providers and the router live in `app/`,
 * and nothing here reads a global that a test would have to stub.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./app/App";
import "./styles.css";

const container = document.getElementById("root");
if (container === null) {
  throw new Error("#root is missing from the document");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
