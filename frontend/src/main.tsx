import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { TenantProvider } from "./tenant/TenantProvider";
import "./theme/tokens.css";
import "./app.css";

const root = document.getElementById("root");
if (!root) throw new Error("index.html sem #root");

createRoot(root).render(
  <StrictMode>
    <TenantProvider>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </TenantProvider>
  </StrictMode>,
);
