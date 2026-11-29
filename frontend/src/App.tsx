import { useCallback, useEffect, useState } from "react";
import { Wallet } from "lucide-react";
import { api } from "./api/client";
import { Layout, type NavSection } from "./components/Layout";
import { useTheme } from "./hooks/useTheme";
import { AuthPage } from "./pages/AuthPage";
import { BankingPage } from "./pages/BankingPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DebtsPage } from "./pages/DebtsPage";
import { PayoffPlanPage } from "./pages/PayoffPlanPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { UserResponse } from "./types/api";

const VALID_SECTIONS: NavSection[] = [
  "dashboard",
  "debts",
  "payoff-plan",
  "banking",
  "settings",
];

function parseHashSection(): NavSection {
  if (typeof window === "undefined") return "dashboard";
  const cleaned = window.location.hash.replace(/^#\/?/, "").toLowerCase();
  if (VALID_SECTIONS.includes(cleaned as NavSection)) {
    return cleaned as NavSection;
  }
  return "dashboard";
}

export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [user, setUser] = useState<UserResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [activeSection, setActiveSection] = useState<NavSection>(parseHashSection);

  useEffect(() => {
    let active = true;

    async function bootstrap() {
      try {
        const currentUser = await api.getMe();
        if (active) {
          setUser(currentUser);
        }
      } catch {
        if (active) {
          setUser(null);
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    }

    void bootstrap();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    function handleHashChange() {
      setActiveSection(parseHashSection());
    }
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  const handleSelectSection = useCallback((section: NavSection) => {
    setActiveSection(section);
    if (typeof window !== "undefined") {
      window.location.hash = `#/${section}`;
    }
  }, []);

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // Clear local session state even if network logout fails.
    } finally {
      setUser(null);
      setAuthNotice("You have been signed out.");
    }
  }

  function handleAccountDeleted() {
    setUser(null);
    setAuthNotice("Your account and all associated financial data have been permanently deleted.");
  }

  if (loading) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-slate-50 text-slate-600 dark:bg-slate-950 dark:text-slate-300">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
          <Wallet className="h-6 w-6 animate-pulse" />
        </div>
        <p className="text-sm font-medium">Loading Debt &amp; Cashflow Tracker...</p>
      </div>
    );
  }

  if (!user) {
    return (
      <AuthPage
        theme={theme}
        onToggleTheme={toggleTheme}
        notice={authNotice}
        onAuthenticated={(authenticatedUser) => {
          setAuthNotice(null);
          setUser(authenticatedUser);
        }}
      />
    );
  }

  return (
    <Layout
      user={user}
      activeSection={activeSection}
      onSelectSection={handleSelectSection}
      theme={theme}
      onToggleTheme={toggleTheme}
      onLogout={handleLogout}
    >
      {activeSection === "dashboard" && <DashboardPage onNavigate={handleSelectSection} />}
      {activeSection === "debts" && <DebtsPage onNavigate={handleSelectSection} />}
      {activeSection === "payoff-plan" && <PayoffPlanPage onNavigate={handleSelectSection} />}
      {activeSection === "banking" && <BankingPage />}
      {activeSection === "settings" && (
        <SettingsPage user={user} onAccountDeleted={handleAccountDeleted} />
      )}
    </Layout>
  );
}
