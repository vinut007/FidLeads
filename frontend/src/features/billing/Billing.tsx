/** Billing & settings: plans, subscription, invoices, usage, cancellation. */
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  BadgeCheck,
  Check,
  CreditCard,
  FileText,
  Settings,
  ShieldCheck,
  Zap,
} from "lucide-react";
import clsx from "clsx";
import { api, ApiError } from "../../lib/api";
import { formatINR, formatNumber, formatDate } from "../../lib/format";
import type { Plan, SubscriptionState } from "../../lib/types";
import { useAuth } from "../../lib/auth";
import { useToast } from "../../components/ui/feedback";
import { Badge, Button, Card, CardHeader, Skeleton, Spinner } from "../../components/ui/primitives";
import { Modal } from "../../components/ui/feedback";
import { Table, Td } from "../../components/ui/data";

interface Invoice {
  id: string;
  invoice_number: string;
  amount_before_gst: number;
  gst_amount: number;
  total_amount: number;
  currency: string;
  status: string;
  issued_at: string | null;
  paid_at: string | null;
  notes: string | null;
}

declare global {
  interface Window {
    Razorpay?: new (options: Record<string, unknown>) => { open: () => void };
  }
}

function loadRazorpay(): Promise<boolean> {
  if (window.Razorpay) return Promise.resolve(true);
  return new Promise((resolve) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve(true);
    script.onerror = () => resolve(false);
    document.body.appendChild(script);
  });
}

export default function Billing() {
  const { me, refreshMe } = useAuth();
  const { push } = useToast();

  const [state, setState] = useState<SubscriptionState | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyPlan, setBusyPlan] = useState<string | null>(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelMode, setCancelMode] = useState<"period" | "now">("period");
  const [cancelling, setCancelling] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [s, p, inv] = await Promise.all([
        api<SubscriptionState>("/billing/subscription"),
        api<Plan[]>("/billing/plans"),
        api<Invoice[]>("/billing/invoices"),
      ]);
      setState(s);
      setPlans(p);
      setInvoices(inv);
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Failed to load billing data.");
    } finally {
      setLoading(false);
    }
  }, [push]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const checkout = async (plan: Plan) => {
    setBusyPlan(plan.code);
    try {
      const order = await api<{
        order_id: string;
        amount_inr: number;
        key_id: string;
      }>("/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan_code: plan.code }),
      });
      const ok = await loadRazorpay();
      if (!ok || !window.Razorpay) {
        push("error", "Could not load the Razorpay checkout script (network blocked?).");
        return;
      }
      const rzp = new window.Razorpay({
        key: order.key_id,
        amount: Math.round(order.amount_inr * 100),
        currency: "INR",
        name: "FIDLEADS",
        description: `${plan.name} plan — monthly subscription`,
        order_id: order.order_id,
        prefill: { email: me?.user.email, name: me?.user.full_name },
        theme: { color: "#4f46e5" },
        handler: async (response: {
          razorpay_payment_id: string;
          razorpay_signature: string;
        }) => {
          try {
            const result = await api<{ message: string; plan_code: string }>(
              "/billing/verify",
              {
                method: "POST",
                body: JSON.stringify({
                  order_id: order.order_id,
                  payment_id: response.razorpay_payment_id,
                  signature: response.razorpay_signature,
                }),
              }
            );
            push("success", result.message);
            await Promise.all([loadAll(), refreshMe()]);
          } catch (e) {
            push("error", e instanceof Error ? e.message : "Verification failed.");
          }
        },
      });
      rzp.open();
    } catch (e) {
      push(
        "error",
        e instanceof ApiError ? e.message : "Checkout could not be started."
      );
    } finally {
      setBusyPlan(null);
    }
  };

  const doCancel = async (e: FormEvent) => {
    e.preventDefault();
    setCancelling(true);
    try {
      const res = await api<{ message: string }>("/billing/cancel", {
        method: "POST",
        body: JSON.stringify({ at_period_end: cancelMode === "period" }),
      });
      push("success", res.message);
      setCancelOpen(false);
      await Promise.all([loadAll(), refreshMe()]);
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Cancellation failed.");
    } finally {
      setCancelling(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-32 w-full" />
        <div className="grid gap-4 md:grid-cols-3">
          <Skeleton className="h-56" />
          <Skeleton className="h-56" />
          <Skeleton className="h-56" />
        </div>
        <div className="flex justify-center">
          <Spinner />
        </div>
      </div>
    );
  }

  const currentPlan = state?.plan;
  const credits = state?.credits;
  const creditPct =
    credits && credits.granted > 0 ? (credits.consumed / credits.granted) * 100 : 0;

  return (
    <div className="space-y-6 animate-fade-in">
      <div>
        <h2 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
          Billing & Settings
        </h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Manage your subscription, credits and invoices for {me?.organization.name}.
        </p>
        {state?.credits.unlimited && (
          <p className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-700 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300">
            <Zap className="h-3.5 w-3.5" />
            TEST MODE — unlimited credits enabled (UNLIMITED_CREDITS=true). Plan limits are
            not enforced; usage is still tracked.
          </p>
        )}
      </div>

      {/* Current plan */}
      <Card>
        <CardHeader
          title="Current subscription"
          subtitle={
            state?.subscription
              ? `Status: ${state.subscription.status}`
              : "You are on the Free plan."
          }
          action={
            state?.subscription?.cancel_at_period_end && (
              <Badge tone="warning">Cancels at period end</Badge>
            )
          }
        />
        <div className="grid gap-6 md:grid-cols-3">
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Plan</p>
            <p className="mt-1 text-2xl font-bold text-slate-900 dark:text-white">
              {currentPlan?.name || "Free"}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              {currentPlan && currentPlan.price_inr > 0
                ? `${formatINR(currentPlan.price_inr)}/month · GST ${currentPlan.gst_percent}% included`
                : "No charges"}
            </p>
          </div>
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Billing period</p>
            <p className="mt-1 text-sm font-medium text-slate-700 dark:text-slate-200">
              {state?.subscription?.current_period_start
                ? `${formatDate(state.subscription.current_period_start)} → ${formatDate(
                    state.subscription.current_period_end
                  )}`
                : "—"}
            </p>
          </div>
          <div>
            <div className="flex items-baseline justify-between">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-400">
                Credits this period
              </p>
              <p className="text-xs text-slate-400">
                {state?.credits.unlimited
                  ? `${formatNumber(credits?.consumed ?? 0)} / ∞`
                  : `${formatNumber(credits?.consumed ?? 0)} / ${formatNumber(credits?.granted ?? 0)}`}
              </p>
            </div>
            <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
              <div
                className={clsx(
                  "h-full rounded-full",
                  creditPct > 90 ? "bg-amber-500" : "bg-brand-500"
                )}
                style={{ width: `${state?.credits.unlimited ? 4 : Math.min(100, creditPct)}%` }}
              />
            </div>
            <p className="mt-1.5 text-xs text-slate-500">
              {state?.credits.unlimited
                ? "Test mode — unlimited"
                : `${formatNumber(credits?.available ?? 0)} available`}
            </p>
          </div>
        </div>
        {state?.subscription && !state.subscription.cancel_at_period_end && (
          <div className="mt-5 border-t border-slate-100 pt-4 dark:border-slate-800">
            <Button variant="outline" size="sm" onClick={() => setCancelOpen(true)}>
              Cancel subscription
            </Button>
          </div>
        )}
      </Card>

      {/* Plans */}
      <div>
        <h3 className="mb-3 text-base font-semibold text-slate-900 dark:text-white">
          Plans
        </h3>
        <div className="grid gap-4 md:grid-cols-3 lg:grid-cols-5">
          {plans.map((p) => {
            const isCurrent = currentPlan?.code === p.code;
            const highlight = p.code === "pro";
            return (
              <div
                key={p.id}
                className={clsx(
                  "flex flex-col rounded-2xl border p-5",
                  highlight
                    ? "border-brand-500 bg-brand-50/50 shadow-lg shadow-brand-500/10 dark:bg-brand-500/5"
                    : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900",
                  isCurrent && "ring-2 ring-emerald-500"
                )}
              >
                <div className="flex items-center justify-between">
                  <h4 className="text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    {p.name}
                  </h4>
                  {isCurrent && (
                    <Badge tone="success">
                      <BadgeCheck className="h-3 w-3" /> Current
                    </Badge>
                  )}
                </div>
                <p className="mt-3 text-2xl font-extrabold text-slate-900 dark:text-white">
                  {p.price_inr > 0 ? formatINR(p.price_inr) : p.code === "enterprise" ? "Custom" : "₹0"}
                  {p.price_inr > 0 && (
                    <span className="text-xs font-medium text-slate-400">/mo</span>
                  )}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  {p.price_inr > 0
                    ? `incl. ${p.gst_percent}% GST · ${formatNumber(p.monthly_credits)} credits`
                    : `${formatNumber(p.monthly_credits)} credits / month`}
                </p>
                <ul className="mt-3 flex-1 space-y-1.5">
                  {p.features.slice(0, 5).map((f) => (
                    <li key={f} className="flex items-start gap-1.5 text-xs text-slate-600 dark:text-slate-300">
                      <Check className="mt-0.5 h-3 w-3 shrink-0 text-emerald-500" />
                      {f}
                    </li>
                  ))}
                </ul>
                <div className="mt-4">
                  {isCurrent ? (
                    <Button variant="outline" size="sm" className="w-full" disabled>
                      Active
                    </Button>
                  ) : p.price_inr > 0 ? (
                    <Button
                      size="sm"
                      className="w-full"
                      loading={busyPlan === p.code}
                      onClick={() => void checkout(p)}
                    >
                      <CreditCard className="h-3.5 w-3.5" /> Upgrade
                    </Button>
                  ) : p.code === "free" ? (
                    <Button variant="outline" size="sm" className="w-full" disabled>
                      Included
                    </Button>
                  ) : (
                    <Button variant="outline" size="sm" className="w-full" disabled>
                      Contact sales
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
        {!state?.payments_configured && (
          <p className="mt-3 flex items-center gap-1.5 text-xs text-amber-600 dark:text-amber-400">
            <ShieldCheck className="h-3.5 w-3.5" />
            Payments are not configured yet — add RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET to
            backend/.env to enable checkout in test mode.
          </p>
        )}
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        {/* Invoices */}
        <Card>
          <CardHeader
            title="Invoices"
            subtitle="GST tax invoices for your payments"
            action={<FileText className="h-4 w-4 text-slate-400" />}
          />
          {invoices.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">
              No invoices yet — they appear after your first payment.
            </p>
          ) : (
            <Table columns={["Invoice", "Amount", "GST", "Total", "Status", "Date"]}>
              {invoices.map((inv) => (
                <tr key={inv.id}>
                  <Td className="font-mono text-xs">{inv.invoice_number}</Td>
                  <Td className="tabular-nums">{formatINR(inv.amount_before_gst)}</Td>
                  <Td className="tabular-nums">{formatINR(inv.gst_amount)}</Td>
                  <Td className="font-medium tabular-nums">{formatINR(inv.total_amount)}</Td>
                  <Td>
                    <Badge tone={inv.status === "paid" ? "success" : "neutral"}>
                      {inv.status}
                    </Badge>
                  </Td>
                  <Td className="whitespace-nowrap text-xs text-slate-500">
                    {formatDate(inv.paid_at || inv.issued_at)}
                  </Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>

        {/* Workspace settings */}
        <Card>
          <CardHeader
            title="Workspace"
            subtitle="Account and workspace details"
            action={<Settings className="h-4 w-4 text-slate-400" />}
          />
          <dl className="space-y-3 text-sm">
            <div className="flex justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
              <dt className="text-slate-500 dark:text-slate-400">Workspace</dt>
              <dd className="font-medium text-slate-800 dark:text-slate-100">
                {me?.organization.name}
              </dd>
            </div>
            <div className="flex justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
              <dt className="text-slate-500 dark:text-slate-400">Slug</dt>
              <dd className="font-mono text-xs text-slate-600 dark:text-slate-300">
                {me?.organization.slug}
              </dd>
            </div>
            <div className="flex justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
              <dt className="text-slate-500 dark:text-slate-400">Your role</dt>
              <dd>
                <Badge tone="brand">{me?.role}</Badge>
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500 dark:text-slate-400">Signed in as</dt>
              <dd className="text-slate-800 dark:text-slate-100">{me?.user.email}</dd>
            </div>
          </dl>
          <div className="mt-5 rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-400">
            <Zap className="mb-1 h-3.5 w-3.5 text-brand-500" />
            Team management, roles and audit log viewers arrive with Phase 7 — roles are
            already enforced by the API.
          </div>
        </Card>
      </div>

      {/* Cancel modal */}
      <Modal open={cancelOpen} onClose={() => setCancelOpen(false)} title="Cancel subscription">
        <form onSubmit={doCancel} className="space-y-4">
          <p className="text-sm text-slate-600 dark:text-slate-300">
            Choose how you'd like to cancel. You'll keep access to paid features until the
            end of the current period unless you cancel immediately.
          </p>
          <div className="space-y-2">
            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
              <input
                type="radio"
                name="mode"
                checked={cancelMode === "period"}
                onChange={() => setCancelMode("period")}
                className="mt-0.5"
              />
              <span className="text-sm">
                <span className="font-medium text-slate-800 dark:text-slate-100">
                  At period end
                </span>
                <span className="block text-xs text-slate-500">
                  Access continues until {formatDate(state?.subscription?.current_period_end)}.
                </span>
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
              <input
                type="radio"
                name="mode"
                checked={cancelMode === "now"}
                onChange={() => setCancelMode("now")}
                className="mt-0.5"
              />
              <span className="text-sm">
                <span className="font-medium text-slate-800 dark:text-slate-100">
                  Immediately
                </span>
                <span className="block text-xs text-slate-500">
                  Downgrade to the Free plan right away.
                </span>
              </span>
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setCancelOpen(false)}>
              Keep subscription
            </Button>
            <Button type="submit" variant="danger" loading={cancelling}>
              Confirm cancellation
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
