import { useEffect, useState, type MouseEvent, type ReactNode } from "react";
import {
  BarChart3,
  Bell,
  CreditCard,
  Landmark,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Settings,
  Sparkles,
  Sun,
  Target,
  Wallet,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { Theme } from "../hooks/useTheme";
import type { AiAssistantStatusResponse, UserResponse } from "../types/api";
import { AskAiDrawer } from "./AskAiDrawer";
import { NotificationBell } from "./NotificationBell";

export type NavSection =
  | "dashboard"
  | "debts"
  | "payoff-plan"
  | "banking"
  | "reports"
  | "notifications"
  | "settings";

interface LayoutProps {
  user: UserResponse;
  activeSection: NavSection;
  onSelectSection: (section: NavSection) => void;
  theme: Theme;
  onToggleTheme: () => void;
  onLogout: () => Promise<void> | void;
  unreadNotificationsCount?: number;
  onUnreadNotificationsCountChange?: (count: number) => void;
  assistantStatusRefreshKey?: number;
  children: ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  shortLabel: string;
  icon: typeof LayoutDashboard;
}> = [
  { id: "dashboard", label: "Dashboard", shortLabel: "Home", icon: LayoutDashboard },
  { id: "debts", label: "Debts", shortLabel: "Debts", icon: CreditCard },
  { id: "payoff-plan", label: "Payoff Plan", shortLabel: "Payoff", icon: Target },
  { id: "banking", label: "Banking & Cashflow", shortLabel: "Banking", icon: Landmark },
  { id: "reports", label: "Reports", shortLabel: "Reports", icon: BarChart3 },
  { id: "notifications", label: "Notifications", shortLabel: "Alerts", icon: Bell },
  { id: "settings", label: "Settings", shortLabel: "Settings", icon: Settings },
];

const MOBILE_BOTTOM_NAV_ITEMS = NAV_ITEMS.filter((item) => item.id !== "notifications");

export function Layout({
  user,
  activeSection,
  onSelectSection,
  theme,
  onToggleTheme,
  onLogout,
  unreadNotificationsCount,
  onUnreadNotificationsCountChange,
  assistantStatusRefreshKey = 0,
  children,
}: LayoutProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [assistantStatus, setAssistantStatus] = useState<AiAssistantStatusResponse | null>(null);
  const [askAiOpen, setAskAiOpen] = useState(false);

  useEffect(() => {
    let active = true;
    void api
      .getAssistantStatus()
      .then((status) => {
        if (!active) return;
        setAssistantStatus(status);
        if (!status.available) {
          setAskAiOpen(false);
        }
      })
      .catch(() => {
        if (!active) return;
        setAssistantStatus(null);
        setAskAiOpen(false);
      });

    return () => {
      active = false;
    };
  }, [user.id, user.role, assistantStatusRefreshKey]);

  const showAskAi = Boolean(assistantStatus?.available);

  function handleNavigate(section: NavSection) {
    onSelectSection(section);
    setMobileMenuOpen(false);
  }

  function handleOpenAskAi() {
    setMobileMenuOpen(false);
    setAskAiOpen(true);
  }

  function handleSkipToMain(e: MouseEvent<HTMLAnchorElement>) {
    e.preventDefault();
    const main = document.getElementById("main-content");
    if (main) {
      main.focus({ preventScroll: true });
      main.scrollIntoView({ block: "start" });
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 transition-colors dark:bg-slate-950 dark:text-slate-100">
      <a
        href="#main-content"
        onClick={handleSkipToMain}
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[70] focus:rounded-xl focus:bg-emerald-600 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white focus:shadow-lg focus:outline-none focus:ring-2 focus:ring-emerald-400 dark:focus:bg-emerald-500 dark:focus:text-slate-950"
      >
        Skip to main content
      </a>
      {/* Desktop Sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-slate-200 bg-white dark:border-slate-800/80 dark:bg-slate-900/95 lg:flex">
        <div className="flex h-16 items-center justify-between gap-2 border-b border-slate-200 px-4 dark:border-slate-800">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-400">
              <Wallet className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold tracking-tight text-slate-900 dark:text-white">
                Debt &amp; Cashflow
              </p>
              <p className="truncate text-[11px] text-slate-500 dark:text-slate-400">
                Manual Ledger • Private
              </p>
            </div>
          </div>
          <NotificationBell
            unreadCount={unreadNotificationsCount}
            onUnreadCountChange={onUnreadNotificationsCountChange}
            onOpenNotifications={() => handleNavigate("notifications")}
            popoverAlign="left"
          />
        </div>

        <nav className="flex-1 space-y-1 p-3" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeSection === item.id;
            const showUnreadBadge =
              item.id === "notifications" &&
              typeof unreadNotificationsCount === "number" &&
              unreadNotificationsCount > 0;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => handleNavigate(item.id)}
                className={`flex w-full items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium transition ${
                  active
                    ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-500/20 dark:bg-emerald-500/15 dark:text-emerald-300 dark:ring-emerald-400/20"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100"
                }`}
              >
                <span className="flex items-center gap-3">
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </span>
                {showUnreadBadge && (
                  <span className="rounded-full bg-rose-600 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white">
                    {unreadNotificationsCount > 99 ? "99+" : unreadNotificationsCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {showAskAi && (
          <div className="px-3 pb-3">
            <button
              type="button"
              onClick={handleOpenAskAi}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-50 px-3.5 py-2.5 text-sm font-semibold text-indigo-700 transition hover:bg-indigo-100 dark:border-indigo-400/30 dark:bg-indigo-500/15 dark:text-indigo-200 dark:hover:bg-indigo-500/25"
            >
              <Sparkles className="h-4 w-4 shrink-0" />
              <span>Ask AI</span>
            </button>
          </div>
        )}

        <div className="border-t border-slate-200 p-4 dark:border-slate-800">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <p className="truncate text-sm font-medium text-slate-900 dark:text-white">
                  {user.username}
                </p>
                <span
                  className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                    user.role === "owner"
                      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                      : user.role === "full"
                        ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                        : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                  }`}
                >
                  {user.role === "owner" ? "Owner" : user.role === "full" ? "Full" : "Read Only"}
                </span>
              </div>
              <p className="truncate text-xs text-slate-500 dark:text-slate-400">{user.email}</p>
            </div>
            <button
              type="button"
              onClick={onToggleTheme}
              title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              aria-label="Toggle color theme"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
          <button
            type="button"
            onClick={() => void onLogout()}
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <LogOut className="h-4 w-4" />
            Sign out
          </button>
        </div>
      </aside>

      {/* Mobile Top Header */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-slate-200 bg-white/90 px-4 backdrop-blur dark:border-slate-800 dark:bg-slate-900/90 lg:hidden">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMobileMenuOpen((prev) => !prev)}
            aria-label="Toggle navigation menu"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 text-slate-700 dark:border-slate-700 dark:text-slate-200"
          >
            {mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
          <div className="flex items-center gap-2">
            <Wallet className="h-5 w-5 text-emerald-500" />
            <span className="text-sm font-semibold text-slate-900 dark:text-white">
              Debt &amp; Cashflow
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {showAskAi && (
            <button
              type="button"
              onClick={handleOpenAskAi}
              aria-label="Open Ask AI assistant"
              title="Ask AI"
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-50 px-2.5 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-100 dark:border-indigo-400/30 dark:bg-indigo-500/15 dark:text-indigo-200 dark:hover:bg-indigo-500/25"
            >
              <Sparkles className="h-4 w-4" />
              <span className="hidden sm:inline">Ask AI</span>
            </button>
          )}
          <NotificationBell
            unreadCount={unreadNotificationsCount}
            onUnreadCountChange={onUnreadNotificationsCountChange}
            onOpenNotifications={() => handleNavigate("notifications")}
            popoverAlign="right"
          />
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label="Toggle color theme"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={() => void onLogout()}
            aria-label="Sign out"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-x-0 top-14 z-30 border-b border-slate-200 bg-white p-3 shadow-lg dark:border-slate-800 dark:bg-slate-900 lg:hidden">
          <nav className="space-y-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeSection === item.id;
              const showUnreadBadge =
                item.id === "notifications" &&
                typeof unreadNotificationsCount === "number" &&
                unreadNotificationsCount > 0;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleNavigate(item.id)}
                  className={`flex w-full items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium ${
                    active
                      ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                      : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  <span className="flex items-center gap-3">
                    <Icon className="h-4 w-4" />
                    <span>{item.label}</span>
                  </span>
                  {showUnreadBadge && (
                    <span className="rounded-full bg-rose-600 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white">
                      {unreadNotificationsCount > 99 ? "99+" : unreadNotificationsCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
          <div className="mt-3 border-t border-slate-200 pt-3 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
            Signed in as <span className="font-medium text-slate-800 dark:text-slate-200">{user.username}</span> ({user.email})
          </div>
        </div>
      )}

      {/* Main Content */}
      <div className="lg:pl-64">
        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto max-w-7xl px-4 py-6 pb-24 focus:outline-none sm:px-6 lg:px-8 lg:py-8 lg:pb-10"
        >
          {user.role === "read_only" && (
            <div className="mb-4 rounded-xl border border-amber-500/30 bg-amber-50 px-4 py-2 text-xs font-medium text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
              You have <strong>Read Only</strong> access to this workspace. You can view dashboards,
              reports, and export data, while changes are restricted.
            </div>
          )}
          {children}
        </main>
      </div>

      {showAskAi && assistantStatus && (
        <AskAiDrawer
          open={askAiOpen}
          onClose={() => setAskAiOpen(false)}
          providerName={assistantStatus.provider_name}
          model={assistantStatus.model}
        />
      )}

      {/* Mobile Bottom Tab Bar */}
      <nav
        aria-label="Mobile quick navigation"
        className="fixed inset-x-0 bottom-0 z-20 grid grid-cols-6 border-t border-slate-200 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 lg:hidden"
      >
        {MOBILE_BOTTOM_NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => handleNavigate(item.id)}
              className={`flex flex-col items-center justify-center gap-1 py-2.5 text-[11px] font-medium ${
                active
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-slate-500 dark:text-slate-400"
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{item.shortLabel}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
