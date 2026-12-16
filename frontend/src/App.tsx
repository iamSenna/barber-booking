import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router";

import { SessionProvider } from "./auth/SessionProvider";
import { Shell } from "./components/Shell";
import { CustomerPage } from "./pages/CustomerPage";
import { BookingPage } from "./pages/BookingPage";
import { MyBookingPage } from "./pages/MyBookingPage";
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
              {/* `/` é o agendamento do cliente (#17, ADR 0005 item 6); o login fica em /painel. */}
              <Route path="/" element={<BookingPage />} />
              <Route path="/r/:token" element={<MyBookingPage />} />
              <Route path="/meus-horarios" element={<CustomerPage />} />
              <Route path="/painel" element={<PainelPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Shell>
        </SessionProvider>
      );
  }
}
