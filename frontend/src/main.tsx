import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
// Bundled, so opening the app tells no font service about it
import "@fontsource-variable/inter";
import "@fontsource-variable/inter-tight";
import "@fontsource-variable/lora";
import "@fontsource-variable/lora/wght-italic.css";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
