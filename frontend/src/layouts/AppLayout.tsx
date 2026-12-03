/** Authenticated application layout: sidebar + topbar + routed content. */
import { useEffect, useState } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import clsx from "clsx";
import { useAuth } from "../lib/auth";
import { api } from "../lib/api";
import type { ModuleInfo } from "../lib/types";
import { Sidebar } from "../components/Sidebar";
import { Topbar } from "../components/Topbar";
import { Spinner } from "../components/ui/primitives";

export default function AppLayout() {
  const { me, loading } = useAuth();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("fidleads_sidebar") === "collapsed"
  );
  const [mobileOpen, setMobileOpen] = useState(false);
  const [modules, setModules] = useState<ModuleInfo[]>([]);

  useEffect(() => {
    localStorage.setItem("fidleads_sidebar", collapsed ? "collapsed" : "expanded");
  }, [collapsed]);

  useEffect(() => {
    if (!me) return;
    api<ModuleInfo[]>("/modules")
      .then(setModules)
      .catch(() => setModules([]));
  }, [me]);

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center">
        <Spinner className="h-8 w-8" />
      </div>
    );
  }

  if (!me) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed((c) => !c)}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        modules={modules}
      />
      <div
        className={clsx(
          "transition-all duration-200",
          collapsed ? "lg:pl-[68px]" : "lg:pl-60"
        )}
      >
        <Topbar onOpenMobile={() => setMobileOpen(true)} modules={modules} />
        <main className="mx-auto w-full max-w-[1400px] px-4 py-6 sm:px-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
