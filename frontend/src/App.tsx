import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router";

import { SessionProvider } from "./auth/SessionProvider";
import { Shell } from "./components/Shell";
import { HomePage } from "./pages/HomePage";
import { PainelPage } from "./pages/PainelPage";
import { PlatformPage } from "./pages/PlatformPage";
import { UnavailablePage } from "./pages/UnavailablePage";
import { useTenant } from "./tenant/tenant-context";

function Bare({ children }: { children: ReactNode }) {
  return (
    <div className="shell">
      <main className="shell__main">{children}</main>
    </div>
  );
}

export function App() {
  const tenant = useTenant();

  switch (tenant.status) {
    // Nada é desenhado antes de saber o tenant: o tema entra nas variáveis CSS primeiro.
    case "loading":
      return null;
    case "platform":
      return (
        <Bare>
          <PlatformPage />
        </Bare>
      );
    case "not-found":
      return (
        <Bare>
          <UnavailablePage kind="not-found" />
        </Bare>
      );
    case "error":
      return (
        <Bare>
          <UnavailablePage kind="error" message={tenant.message} />
        </Bare>
      );
    case "tenant":
      return (
        <SessionProvider>
          <Shell>
            <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/painel" element={<PainelPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Shell>
        </SessionProvider>
      );
  }
}
