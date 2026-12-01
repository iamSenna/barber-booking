import { Navigate, Route, Routes } from "react-router";

import { SessionProvider } from "./auth/SessionProvider";
import { Shell } from "./components/Shell";
import { HomePage } from "./pages/HomePage";
import { PainelPage } from "./pages/PainelPage";
import { PlatformPage } from "./pages/PlatformPage";
import { useTenant } from "./tenant/tenant-context";

export function App() {
  const tenant = useTenant();

  // Nada é desenhado antes de saber o tenant: o tema entra nas variáveis CSS primeiro.
  if (tenant.status === "loading") return null;

  if (tenant.status !== "tenant") {
    const message = tenant.status === "error" ? tenant.message : undefined;
    return (
      <div className="shell">
        <main className="shell__main">
          <PlatformPage message={message} />
        </main>
      </div>
    );
  }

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
