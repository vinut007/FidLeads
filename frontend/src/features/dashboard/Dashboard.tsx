/** Overview dashboard — every number comes from the real API. */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowUpRight,
  Briefcase,
  Database,
  FileSpreadsheet,
  FolderKanban,
  MailCheck,
  MailOpen,
  PlayCircle,
  Zap,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../../lib/api";
import { formatNumber, timeAgo } from "../../lib/format";
import type { DashboardSummary } from "../../lib/types";
import { useAuth } from "../../lib/auth";
import { Badge, Card, CardHeader, EmptyState, Skeleton } from "../../components/ui/primitives";
import { StatCard, Table, Td } from "../../components/ui/data";

const statusTone: Record<string, "success" | "info" | "warning" | "danger" | "neutral"> = {
  completed: "success",
  running: "info",
  queued: "neutral",
  failed: "danger",
  canceled: "warning",
};

function actionLabel(action: string): string {
  return action
    .split(".")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" · ");
}

export default function Dashboard() {
  const { me } = useAuth();
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api<DashboardSummary>("/dashboard/summary")
      .then((d) => alive && setData(d))
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, []);

  if (error) {
    return (
      <EmptyState
        title="Could not load the dashboard"
        description={error}
        action={
          <button
            onClick={() => window.location.reload()}
            className="text-sm font-medium text-brand-600 hover:underline"
          >
            Retry
          </button>
        }
      />
    );
  }

  const loading = !data;
  const d = data;
  const creditPct =
    d && d.credits_granted > 0 ? (d.credits_consumed / d.credits_granted) * 100 : 0;

  return (
    <div className="space-y-6 animate-fade-in">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Welcome back, {me?.user.full_name?.split(" ")[0]} 👋
          </h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Real-time overview of your {me?.organization.name} workspace.
          </p>
        </div>
        <Link
          to="/app/modules/text-intelligence"
          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-brand-700"
        >
          Run a tool <ArrowUpRight className="h-4 w-4" />
        </Link>
      </div>

      {/* KPI grid */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Total projects" value={formatNumber(d?.total_projects ?? 0)} icon={<FolderKanban className="h-5 w-5" />} loading={loading} tone="brand" />
        <StatCard label="Records processed" value={formatNumber(d?.total_records_processed ?? 0)} icon={<Database className="h-5 w-5" />} loading={loading} tone="info" hint="across all jobs" />
        <StatCard label="Businesses discovered" value={formatNumber(d?.businesses_discovered ?? 0)} icon={<Briefcase className="h-5 w-5" />} loading={loading} tone="success" />
        <StatCard label="Files processed" value={formatNumber(d?.files_processed ?? 0)} icon={<FileSpreadsheet className="h-5 w-5" />} loading={loading} tone="neutral" />
        <StatCard label="Emails extracted" value={formatNumber(d?.emails_extracted ?? 0)} icon={<MailOpen className="h-5 w-5" />} loading={loading} tone="warning" />
        <StatCard label="Emails verified" value={formatNumber(d?.emails_verified ?? 0)} icon={<MailCheck className="h-5 w-5" />} loading={loading} tone="success" />
        <StatCard label="Active processing jobs" value={formatNumber(d?.active_jobs ?? 0)} icon={<PlayCircle className="h-5 w-5" />} loading={loading} tone="info" />
        <StatCard
          label="Credits used this month"
          value={
            d
              ? d.credits_unlimited
                ? `${formatNumber(d.credits_consumed)} / ∞`
                : `${formatNumber(d.credits_consumed)} / ${formatNumber(d.credits_granted)}`
              : "—"
          }
          icon={<Zap className="h-5 w-5" />}
          loading={loading}
          tone={creditPct > 90 ? "warning" : "brand"}
          hint={d ? (d.credits_unlimited ? "test mode · unlimited" : `${formatNumber(d.credits_available)} available`) : undefined}
        />
      </div>

      {/* Charts + credits */}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title="Processing history"
            subtitle="Records processed per day (last 14 days)"
            action={
              <span className="flex items-center gap-1.5 text-xs text-slate-400">
                <Activity className="h-3.5 w-3.5" /> live data
              </span>
            }
          />
          {loading ? (
            <Skeleton className="h-56 w-full" />
          ) : (
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={d!.usage_series} margin={{ top: 4, right: 8, left: -18, bottom: 0 }}>
                  <defs>
                    <linearGradient id="recordsFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#6366f1" stopOpacity={0.35} />
                      <stop offset="100%" stopColor="#6366f1" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#334155" opacity={0.25} />
                  <XAxis
                    dataKey="date"
                    tickFormatter={(v: string) => v.slice(5)}
                    tick={{ fontSize: 11, fill: "#94a3b8" }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} allowDecimals={false} />
                  <Tooltip
                    contentStyle={{
                      background: "#0f172a",
                      border: "1px solid #334155",
                      borderRadius: 8,
                      fontSize: 12,
                      color: "#e2e8f0",
                    }}
                    labelFormatter={(l) => `Date: ${l}`}
                  />
                  <Area
                    type="monotone"
                    dataKey="records"
                    name="Records"
                    stroke="#6366f1"
                    strokeWidth={2}
                    fill="url(#recordsFill)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card>
          <CardHeader
            title="Monthly credits"
            subtitle={d?.credits_unlimited ? "Test mode — plan limits disabled" : "Plan allowance consumption"}
          />
          {loading ? (
            <Skeleton className="h-24 w-full" />
          ) : (
            <div className="space-y-4">
              <div>
                <div className="flex items-baseline justify-between">
                  <span className="text-3xl font-bold text-slate-900 dark:text-white">
                    {formatNumber(d!.credits_consumed)}
                  </span>
                  <span className="text-sm text-slate-500">
                    {d!.credits_unlimited ? "of ∞" : `of ${formatNumber(d!.credits_granted)}`}
                  </span>
                </div>
                <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                  <div
                    className={`h-full rounded-full transition-all ${creditPct > 90 ? "bg-amber-500" : "bg-brand-500"}`}
                    style={{ width: `${d!.credits_unlimited ? 4 : Math.min(100, creditPct)}%` }}
                  />
                </div>
                <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                  {d!.credits_unlimited
                    ? "Unlimited credits — usage is tracked but never blocks a job."
                    : `${formatNumber(d!.credits_available)} credits remaining · ${
                        d!.credits_period_start ? `since ${d!.credits_period_start}` : ""
                      }`}
                </p>
              </div>
              <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-400">
                1 credit ≈ 1 record processed. Jobs deduct credits only after successful
                processing.
              </div>
              <Link
                to="/app/billing"
                className="block rounded-lg border border-slate-200 px-3 py-2 text-center text-sm font-medium text-brand-600 hover:bg-brand-50 dark:border-slate-700 dark:text-brand-400 dark:hover:bg-brand-500/10"
              >
                Manage plan & billing
              </Link>
            </div>
          )}
        </Card>
      </div>

      {/* History + activities */}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Recent jobs" subtitle="Latest processing activity in this workspace" />
          {loading ? (
            <Skeleton className="h-40 w-full" />
          ) : d!.processing_history.length === 0 ? (
            <EmptyState
              icon={<PlayCircle className="h-6 w-6" />}
              title="No jobs yet"
              description="Run your first tool and jobs will appear here with live progress."
              action={
                <Link
                  to="/app/modules/text-intelligence"
                  className="text-sm font-medium text-brand-600 hover:underline"
                >
                  Open Text Intelligence →
                </Link>
              }
            />
          ) : (
            <Table columns={["Tool", "Records", "Status", "Progress", "When"]}>
              {d!.processing_history.map((j) => (
                <tr key={j.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                  <Td>
                    <Link
                      to={`/app/tools/${j.tool}`}
                      className="font-medium text-slate-900 hover:text-brand-600 dark:text-white dark:hover:text-brand-400"
                    >
                      {j.tool}
                    </Link>
                    <p className="mt-0.5 max-w-[220px] truncate text-xs text-slate-400">{j.name}</p>
                  </Td>
                  <Td className="tabular-nums">
                    {formatNumber(j.processed_records)}
                    {j.failed_records > 0 && (
                      <span className="ml-1 text-xs text-red-500">(+{j.failed_records} failed)</span>
                    )}
                  </Td>
                  <Td>
                    <Badge tone={statusTone[j.status] ?? "neutral"}>{j.status}</Badge>
                  </Td>
                  <Td>
                    <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                      <div
                        className={`h-full rounded-full ${j.status === "failed" ? "bg-red-500" : "bg-brand-500"}`}
                        style={{ width: `${j.progress}%` }}
                      />
                    </div>
                  </Td>
                  <Td className="whitespace-nowrap text-xs text-slate-500">{timeAgo(j.created_at)}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>

        <Card>
          <CardHeader title="Recent activity" subtitle="Audit trail of workspace events" />
          {loading ? (
            <Skeleton className="h-40 w-full" />
          ) : d!.recent_activities.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">No activity recorded yet.</p>
          ) : (
            <ul className="space-y-3">
              {d!.recent_activities.map((a, i) => (
                <li key={i} className="flex items-start gap-3">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-brand-500" />
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-slate-700 dark:text-slate-200">
                      {actionLabel(a.action)}
                    </p>
                    <p className="text-xs text-slate-400">{timeAgo(a.created_at)}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
