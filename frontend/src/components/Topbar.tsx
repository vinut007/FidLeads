/** Top navigation bar: search, notifications, credits, theme, profile. */
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import clsx from "clsx";
import {
  Bell,
  LogOut,
  Menu,
  Moon,
  Search,
  Settings,
  Sun,
  User,
  Zap,
} from "lucide-react";
import { useAuth } from "../lib/auth";
import { useTheme } from "../lib/theme";
import { api } from "../lib/api";
import { formatNumber, titleFromSlug } from "../lib/format";
import type { ModuleInfo, NotificationItem } from "../lib/types";
import { Badge, Spinner } from "./ui/primitives";

function pageTitle(pathname: string): string {
  if (pathname === "/app") return "Overview";
  const moduleMatch = pathname.match(/\/app\/modules\/([^/]+)/);
  if (moduleMatch) return titleFromSlug(moduleMatch[1]);
  if (pathname.startsWith("/app/tools/")) return "Tool";
  if (pathname.startsWith("/app/billing")) return "Billing & Settings";
  return "FIDLEADS";
}

export function Topbar({
  onOpenMobile,
  modules,
}: {
  onOpenMobile: () => void;
  modules: ModuleInfo[];
}) {
  const { me, logout, refreshMe } = useAuth();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  const location = useLocation();

  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [notifLoading, setNotifLoading] = useState(false);
  const searchRef = useRef<HTMLDivElement>(null);
  const notifRef = useRef<HTMLDivElement>(null);
  const profileRef = useRef<HTMLDivElement>(null);

  // Cmd/Ctrl+K focuses search
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        document.getElementById("global-search")?.focus();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  // Close dropdowns on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (searchRef.current && !searchRef.current.contains(e.target as Node)) setSearchOpen(false);
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) setNotifOpen(false);
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) setProfileOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  useEffect(() => {
    setNotifOpen(false);
    setProfileOpen(false);
    setSearchOpen(false);
  }, [location.pathname]);

  const searchResults = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const out: { label: string; sub: string; path: string }[] = [];
    for (const m of modules) {
      if (m.name.toLowerCase().includes(q) || m.id.includes(q)) {
        out.push({ label: m.name, sub: "Module", path: `/app/modules/${m.id}` });
      }
      for (const t of m.tools) {
        if (t.name.toLowerCase().includes(q) || t.id.includes(q)) {
          out.push({ label: t.name, sub: m.name, path: `/app/tools/${t.id}` });
        }
      }
    }
    return out.slice(0, 6);
  }, [query, modules]);

  const openNotifications = async () => {
    setNotifOpen((v) => !v);
    if (!notifOpen && notifications.length === 0) {
      setNotifLoading(true);
      try {
        const items = await api<NotificationItem[]>("/notifications");
        setNotifications(items);
      } catch {
        /* ignore */
      } finally {
        setNotifLoading(false);
      }
    }
  };

  const markAllRead = async () => {
    try {
      await api("/notifications/read-all", { method: "POST" });
      setNotifications((n) => n.map((x) => ({ ...x, is_read: true })));
    } catch {
      /* ignore */
    }
  };

  const unread = notifications.filter((n) => !n.is_read).length;
  const credits = me?.credits;

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-slate-200 bg-white/80 px-4 backdrop-blur dark:border-slate-800 dark:bg-slate-950/80">
      <button
        onClick={onOpenMobile}
        className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 lg:hidden dark:hover:bg-slate-800"
        aria-label="Open menu"
      >
        <Menu className="h-5 w-5" />
      </button>

      <h1 className="hidden text-sm font-semibold text-slate-900 sm:block dark:text-white">
        {pageTitle(location.pathname)}
      </h1>

      {/* Search */}
      <div ref={searchRef} className="relative ml-auto w-full max-w-xs sm:max-w-sm">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        <input
          id="global-search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setSearchOpen(true);
          }}
          onFocus={() => setSearchOpen(true)}
          placeholder="Search modules and tools…"
          className="input h-9 pl-9 pr-12 text-sm"
        />
        <kbd className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-400 sm:block dark:border-slate-700 dark:bg-slate-800">
          ⌘K
        </kbd>
        {searchOpen && query.trim() && (
          <div className="absolute left-0 right-0 top-full mt-1 overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xl animate-fade-in dark:border-slate-700 dark:bg-slate-900">
            {searchResults.length === 0 ? (
              <p className="px-3 py-3 text-sm text-slate-500">No matches found.</p>
            ) : (
              searchResults.map((r) => (
                <button
                  key={r.path + r.label}
                  onClick={() => {
                    navigate(r.path);
                    setQuery("");
                    setSearchOpen(false);
                  }}
                  className="flex w-full items-center justify-between px-3 py-2.5 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  <span className="font-medium text-slate-800 dark:text-slate-100">{r.label}</span>
                  <span className="text-xs text-slate-400">{r.sub}</span>
                </button>
              ))
            )}
          </div>
        )}
      </div>

      {/* Credits pill */}
      {credits && (
        <NavLinkLike to="/app/billing">
          <span className="hidden items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-600 hover:border-brand-300 md:inline-flex dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">
            <Zap className="h-3.5 w-3.5 text-brand-500" />
            {credits.unlimited ? "Unlimited credits" : `${formatNumber(credits.available)} credits`}
          </span>
        </NavLinkLike>
      )}

      {/* Notifications */}
      <div ref={notifRef} className="relative">
        <button
          onClick={openNotifications}
          className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
          aria-label="Notifications"
        >
          <Bell className="h-5 w-5" />
          {unread > 0 && (
            <span className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[9px] font-bold text-white">
              {unread}
            </span>
          )}
        </button>
        {notifOpen && (
          <div className="absolute right-0 top-full mt-2 w-80 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl animate-fade-in dark:border-slate-700 dark:bg-slate-900">
            <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3 dark:border-slate-800">
              <span className="text-sm font-semibold text-slate-900 dark:text-white">Notifications</span>
              {unread > 0 && (
                <button
                  onClick={markAllRead}
                  className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
                >
                  Mark all read
                </button>
              )}
            </div>
            <div className="max-h-72 overflow-y-auto">
              {notifLoading ? (
                <div className="flex justify-center py-6">
                  <Spinner />
                </div>
              ) : notifications.length === 0 ? (
                <p className="px-4 py-6 text-center text-sm text-slate-500">
                  You're all caught up.
                </p>
              ) : (
                notifications.map((n) => (
                  <div
                    key={n.id}
                    className={clsx(
                      "border-b border-slate-50 px-4 py-3 last:border-0 dark:border-slate-800/60",
                      !n.is_read && "bg-brand-50/50 dark:bg-brand-500/5"
                    )}
                  >
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{n.title}</p>
                    {n.body && (
                      <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{n.body}</p>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>

      {/* Theme toggle */}
      <button
        onClick={toggle}
        className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
        aria-label="Toggle theme"
      >
        {theme === "dark" ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
      </button>

      {/* Profile */}
      <div ref={profileRef} className="relative">
        <button
          onClick={() => setProfileOpen((v) => !v)}
          className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-purple-600 text-xs font-bold text-white"
          aria-label="Profile menu"
        >
          {(me?.user.full_name || "?").charAt(0).toUpperCase()}
        </button>
        {profileOpen && me && (
          <div className="absolute right-0 top-full mt-2 w-60 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl animate-fade-in dark:border-slate-700 dark:bg-slate-900">
            <div className="border-b border-slate-100 px-4 py-3 dark:border-slate-800">
              <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">
                {me.user.full_name}
              </p>
              <p className="truncate text-xs text-slate-500">{me.user.email}</p>
              <div className="mt-2 flex items-center gap-2">
                <Badge tone="brand">{me.subscription?.plan_name || "Free"}</Badge>
                <Badge tone="neutral">{me.role}</Badge>
              </div>
            </div>
            <div className="p-1.5">
              <button
                onClick={() => navigate("/app/billing")}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <Settings className="h-4 w-4" /> Billing & Settings
              </button>
              <button
                onClick={() => navigate("/app")}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <User className="h-4 w-4" /> Workspace
              </button>
              <button
                onClick={() => {
                  void logout().then(() => navigate("/"));
                }}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
              >
                <LogOut className="h-4 w-4" /> Sign out
              </button>
            </div>
          </div>
        )}
      </div>
      <span className="sr-only" onClick={() => refreshMe()} />
    </header>
  );
}

/** Lightweight wrapper to keep JSX tidy for the credits pill. */
function NavLinkLike({ to, children }: { to: string; children: React.ReactNode }) {
  const navigate = useNavigate();
  return (
    <button onClick={() => navigate(to)} className="hidden md:block">
      {children}
    </button>
  );
}
