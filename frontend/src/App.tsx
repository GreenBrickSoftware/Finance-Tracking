import { useCallback, useEffect, useState } from "react";
import { Wallet } from "lucide-react";
import { api } from "./api/client";
import { Layout, type NavSection } from "./components/Layout";
import { AuthRoleProvider } from "./contexts/AuthRoleContext";
import { useTheme } from "./hooks/useTheme";
import { AuthPage } from "./pages/AuthPage";
import { BankRegisterPage } from "./pages/BankRegisterPage";
import { BankingPage } from "./pages/BankingPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DebtsPage } from "./pages/DebtsPage";
import { NotificationsPage } from "./pages/NotificationsPage";
import { PayoffPlanPage } from "./pages/PayoffPlanPage";
import { ReportsPage } from "./pages/ReportsPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { UserResponse } from "./types/api";

const VALID_SECTIONS: NavSection[] = [
  "dashboard",
  "debts",
  "payoff-plan",
  "banking",
  "reports",
  "notifications",
  "settings",
];

interface ParsedRoute {
  section: NavSection;
  bankRegisterAssetId: number | null;
  openAddForm: boolean;
  inviteToken: string | null;
}

const BANK_REGISTER_PATTERN = /^banking\/(\d+)\/(?:transactions|history)$/;
const INVITE_PATTERN = /^invite\/([^/?#]+)$/i;

function parseRouteLocation(): ParsedRoute {
  if (typeof window === "undefined") {
    return { section: "dashboard", bankRegisterAssetId: null, openAddForm: false, inviteToken: null };
  }

  const rawHash = window.location.hash.replace(/^#\/?/, "");
  const fallbackPath = window.location.pathname.replace(/^\/+/, "");
  const rawRoute = rawHash || fallbackPath;
  const [pathPart, queryPart = ""] = rawRoute.split("?");
  const trimmedPath = pathPart.replace(/\/+$/, "");
  const inviteMatch = INVITE_PATTERN.exec(trimmedPath);
  if (inviteMatch) {
    return {
      section: "dashboard",
      bankRegisterAssetId: null,
      openAddForm: false,
      inviteToken: decodeURIComponent(inviteMatch[1]),
    };
  }

  const cleanedPath = trimmedPath.toLowerCase();

  const registerMatch = BANK_REGISTER_PATTERN.exec(cleanedPath);
  if (registerMatch) {
    const assetId = Number.parseInt(registerMatch[1], 10);
    if (Number.isInteger(assetId) && assetId > 0) {
      const searchParams = new URLSearchParams(queryPart || window.location.search);
      const openAddForm = searchParams.get("add") === "1" || searchParams.get("add") === "true";
      return {
        section: "banking",
        bankRegisterAssetId: assetId,
        openAddForm,
        inviteToken: null,
      };
    }
  }

  if (VALID_SECTIONS.includes(cleanedPath as NavSection)) {
    return {
      section: cleanedPath as NavSection,
      bankRegisterAssetId: null,
      openAddForm: false,
      inviteToken: null,
    };
  }
  return { section: "dashboard", bankRegisterAssetId: null, openAddForm: false, inviteToken: null };
}

export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [user, setUser] = useState<UserResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [unreadNotificationsCount, setUnreadNotificationsCount] = useState<number>(0);
  const [assistantStatusRefreshKey, setAssistantStatusRefreshKey] = useState<number>(0);
  const [route, setRoute] = useState<ParsedRoute>(parseRouteLocation);
  const activeSection = route.section;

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
    if (!user) {
      setUnreadNotificationsCount(0);
      return;
    }
    let active = true;
    void api
      .listInAppNotifications({ limit: 1 })
      .then((res) => {
        if (active) {
          setUnreadNotificationsCount(res.unread_count);
        }
      })
      .catch(() => {
        // Ignore lightweight badge fetch errors.
      });
    return () => {
      active = false;
    };
  }, [user]);

  useEffect(() => {
    function handleHashChange() {
      setRoute(parseRouteLocation());
    }
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  const handleAssistantStatusChanged = useCallback(() => {
    setAssistantStatusRefreshKey((prev) => prev + 1);
  }, []);

  const handleSelectSection = useCallback((section: NavSection) => {
    setRoute({ section, bankRegisterAssetId: null, openAddForm: false, inviteToken: null });
    if (typeof window !== "undefined") {
      window.location.hash = `#/${section}`;
    }
  }, []);

  const handleOpenBankRegister = useCallback(
    (assetId: number, options?: { openAddForm?: boolean }) => {
      const openAddForm = Boolean(options?.openAddForm);
      setRoute({
        section: "banking",
        bankRegisterAssetId: assetId,
        openAddForm,
        inviteToken: null,
      });
      if (typeof window !== "undefined") {
        window.location.hash = openAddForm
          ? `#/banking/${assetId}/transactions?add=1`
          : `#/banking/${assetId}/transactions`;
      }
    },
    []
  );

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // Clear local session state even if network logout fails.
    } finally {
      setUser(null);
      setUnreadNotificationsCount(0);
      setAuthNotice("You have been signed out.");
    }
  }

  function handleAccountDeleted() {
    setUser(null);
    setUnreadNotificationsCount(0);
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
        inviteToken={route.inviteToken}
        onClearInvite={() => handleSelectSection("dashboard")}
        onAuthenticated={(authenticatedUser) => {
          setAuthNotice(null);
          setUser(authenticatedUser);
          if (route.inviteToken) {
            handleSelectSection("dashboard");
          }
        }}
      />
    );
  }

  return (
    <AuthRoleProvider role={user.role}>
    <Layout
      user={user}
      activeSection={activeSection}
      onSelectSection={handleSelectSection}
      theme={theme}
      onToggleTheme={toggleTheme}
      onLogout={handleLogout}
      unreadNotificationsCount={unreadNotificationsCount}
      onUnreadNotificationsCountChange={setUnreadNotificationsCount}
      assistantStatusRefreshKey={assistantStatusRefreshKey}
    >
      {activeSection === "dashboard" && <DashboardPage onNavigate={handleSelectSection} />}
      {activeSection === "debts" && <DebtsPage onNavigate={handleSelectSection} />}
      {activeSection === "payoff-plan" && <PayoffPlanPage onNavigate={handleSelectSection} />}
      {activeSection === "banking" &&
        (route.bankRegisterAssetId != null ? (
          <BankRegisterPage
            assetId={route.bankRegisterAssetId}
            initialOpenAddForm={route.openAddForm}
            onBack={() => handleSelectSection("banking")}
            onSelectAccount={(nextId) => handleOpenBankRegister(nextId, { openAddForm: false })}
          />
        ) : (
          <BankingPage onOpenRegister={handleOpenBankRegister} />
        ))}
      {activeSection === "reports" && <ReportsPage />}
      {activeSection === "notifications" && (
        <NotificationsPage onUnreadCountChange={setUnreadNotificationsCount} />
      )}
      {activeSection === "settings" && (
        <SettingsPage
          user={user}
          onAccountDeleted={handleAccountDeleted}
          onAssistantStatusChanged={handleAssistantStatusChanged}
        />
      )}
    </Layout>
    </AuthRoleProvider>
  );
}
