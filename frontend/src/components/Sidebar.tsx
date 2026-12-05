/** Application sidebar: workspace + every module, collapsible, responsive drawer. */
import { NavLink } from "react-router-dom";
import clsx from "clsx";
import {
  BarChart3,
  Briefcase,
  Building2,
  Code2,
  Cpu,
  Crosshair,
  LayoutDashboard,
  Mail,
  Magnet,
  Phone,
  Radar,
  Repeat2,
  ScanLine,
  Settings,
  Sparkles,
  Type,
  Workflow,
  ChevronsLeft,
  ChevronsRight,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { ModuleInfo } from "../lib/types";

export interface NavItem {
  id: string;
  label: string;
  path: string;
  icon: LucideIcon;
  moduleId?: string;
}

export const groups: { title: string; items: NavItem[] }[] = [
  {
    title: "Workspace",
    items: [
      { id: "home", label: "Home", path: "/app", icon: LayoutDashboard },
      { id: "overview", label: "Overview", path: "/app/overview", icon: LayoutDashboard },
    ],
  },
  {
    title: "Intelligence",
    items: [
      { id: "business-intelligence", label: "Business Intelligence", path: "/app/modules/business-intelligence", icon: Radar, moduleId: "business-intelligence" },
      { id: "lead-generation", label: "Lead Generation", path: "/app/modules/lead-generation", icon: Magnet, moduleId: "lead-generation" },
      { id: "lead-discovery", label: "Lead Discovery", path: "/app/modules/lead-discovery", icon: Crosshair, moduleId: "lead-discovery" },
      { id: "email-intelligence", label: "Email Intelligence", path: "/app/modules/email-intelligence", icon: Mail, moduleId: "email-intelligence" },
      { id: "phone-intelligence", label: "Phone Intelligence", path: "/app/modules/phone-intelligence", icon: Phone, moduleId: "phone-intelligence" },
      { id: "text-intelligence", label: "Text Intelligence", path: "/app/modules/text-intelligence", icon: Type, moduleId: "text-intelligence" },
      { id: "job-intelligence", label: "Job Intelligence", path: "/app/modules/job-intelligence", icon: Briefcase, moduleId: "job-intelligence" },
      { id: "company-intelligence", label: "Company Intelligence", path: "/app/modules/company-intelligence", icon: Building2, moduleId: "company-intelligence" },
    ],
  },
  {
    title: "Data",
    items: [
      { id: "data-extraction", label: "Data Extraction", path: "/app/modules/data-extraction", icon: ScanLine, moduleId: "data-extraction" },
      { id: "file-conversion", label: "File Conversion", path: "/app/modules/file-conversion", icon: Repeat2, moduleId: "file-conversion" },
      { id: "ai-intelligence", label: "AI Intelligence", path: "/app/modules/ai-intelligence", icon: Sparkles, moduleId: "ai-intelligence" },
      { id: "data-analytics", label: "Data Analytics", path: "/app/modules/data-analytics", icon: BarChart3, moduleId: "data-analytics" },
    ],
  },
  {
    title: "Automation",
    items: [
      { id: "distributed-processing", label: "Distributed Processing", path: "/app/modules/distributed-processing", icon: Cpu, moduleId: "distributed-processing" },
      { id: "workflow-automation", label: "Workflow Automation", path: "/app/modules/workflow-automation", icon: Workflow, moduleId: "workflow-automation" },
      { id: "developer-api", label: "Developer API", path: "/app/modules/developer-api", icon: Code2, moduleId: "developer-api" },
    ],
  },
  {
    title: "Account",
    items: [
      { id: "saas-management", label: "Billing & Settings", path: "/app/billing", icon: Settings, moduleId: "saas-management" },
    ],
  },
];

export function Sidebar({
  collapsed,
  onToggle,
  mobileOpen,
  onCloseMobile,
  modules,
}: {
  collapsed: boolean;
  onToggle: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  modules: ModuleInfo[];
}) {
  const moduleMap = Object.fromEntries(modules.map((m) => [m.id, m]));

  const renderItems = (items: NavItem[], title: string) => (
    <div key={title} className="mb-4">
      {!collapsed && (
        <p className="mb-1 px-3 text-[11px] font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500">
          {title}
        </p>
      )}
      <ul className="space-y-0.5">
        {items.map((item) => {
          const mod = item.moduleId ? moduleMap[item.moduleId] : undefined;
          const soon = mod ? mod.available_tool_count === 0 && item.moduleId !== "saas-management" : false;
          const Icon = item.icon;
          return (
            <li key={item.id}>
              <NavLink
                to={item.path}
                end={item.path === "/app"}
                onClick={onCloseMobile}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  clsx(
                    "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition",
                    isActive
                      ? "bg-brand-600/10 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100",
                    collapsed && "justify-center px-2"
                  )
                }
              >
                <Icon className="h-[18px] w-[18px] shrink-0" />
                {!collapsed && (
                  <>
                    <span className="truncate">{item.label}</span>
                    {soon && (
                      <span className="ml-auto rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                        Soon
                      </span>
                    )}
                  </>
                )}
              </NavLink>
            </li>
          );
        })}
      </ul>
    </div>
  );

  return (
    <>
      {/* Mobile overlay */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 bg-slate-950/50 backdrop-blur-sm lg:hidden"
          onClick={onCloseMobile}
        />
      )}
      <aside
        className={clsx(
          "fixed inset-y-0 left-0 z-50 flex flex-col border-r border-slate-200 bg-white transition-all duration-200 dark:border-slate-800 dark:bg-slate-900",
          collapsed ? "w-[68px]" : "w-60",
          mobileOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0"
        )}
      >
        {/* Brand */}
        <div
          className={clsx(
            "flex h-14 items-center border-b border-slate-200 dark:border-slate-800",
            collapsed ? "justify-center px-2" : "justify-between px-4"
          )}
        >
          <NavLink to="/" className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-purple-600 text-sm font-bold text-white">
              F
            </span>
            {!collapsed && (
              <span className="text-base font-bold tracking-tight text-slate-900 dark:text-white">
                FIDLEADS
              </span>
            )}
          </NavLink>
          {!collapsed && (
            <button
              onClick={onCloseMobile}
              className="rounded p-1 text-slate-400 hover:text-slate-600 lg:hidden dark:hover:text-slate-200"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Nav */}
        <nav className="flex-1 overflow-y-auto px-2 py-3">
          {groups.map((g) => renderItems(g.items, g.title))}
        </nav>

        {/* Collapse toggle (desktop) */}
        <div className="hidden border-t border-slate-200 p-2 lg:block dark:border-slate-800">
          <button
            onClick={onToggle}
            className="flex w-full items-center justify-center gap-2 rounded-lg px-2 py-2 text-xs font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            {collapsed ? (
              <ChevronsRight className="h-4 w-4" />
            ) : (
              <>
                <ChevronsLeft className="h-4 w-4" />
                <span>Collapse</span>
              </>
            )}
          </button>
        </div>
      </aside>
    </>
  );
}
