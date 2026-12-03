/** Platform admin — `/Vinut`. Gated server-side; this UI only reflects it. */
import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { Activity, ShieldCheck, Users, LogIn, KeyRound, CalendarPlus, Trash2, Save } from "lucide-react";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { Button, Card, CardHeader, Badge, Spinner, EmptyState } from "../../components/ui/primitives";
import { StatCard } from "../../components/ui/data";
import { useToast } from "../../components/ui/feedback";

interface AdminStats {
  total_users: number;
  logged_in_today: number;
  logins_today: number;
  currently_online: number;
  total_logins: number;
  failed_logins: number;
  online_window_seconds: number;
}
interface AdminUser {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_admin: boolean;
  is_superuser: boolean;
  role: string | null;
  organization_name: string | null;
  plan_code: string | null;
  plan_name: string | null;
  subscription_status: string | null;
  credits_available: number | null;
  created_at: string | null;
  last_login_at: string | null;
  last_login_location: string | null;
  last_seen_at: string | null;
  online: boolean;
  last_ip: string | null;
  login_count: number;
}
interface AdminEvent {
  id: string;
  title: string;
  body: string | null;
  kind: string;
  media_kind: string | null;
  media_url: string | null;
  bg_color: string | null;
  bg_media: boolean;
  is_published: boolean;
  pinned: boolean;
  created_at: string | null;
}
interface Permission { key: string; label: string; detail: string }
interface Plan { id: string; code: string; name: string }
interface GuestCodeItem {
  id: string;
  code: string;
  label: string | null;
  expires_at: string | null;
  is_active: boolean;
  plan_code: string | null;
  credits: number | null;
  unlimited_credits: boolean;
  used_at: string | null;
  created_at: string | null;
}

const fmt = (d: string | null) => (d ? new Date(d).toLocaleString() : "—");

export default function AdminPage() {
  const { me, loading, login, logout } = useAuth();
  const { push } = useToast();
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [events, setEvents] = useState<AdminEvent[]>([]);
  const [perms, setPerms] = useState<Permission[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [guestCodes, setGuestCodes] = useState<GuestCodeItem[]>([]);
  const [gcBusy, setGcBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // login form
  const [email, setEmail] = useState("Vinutnaik60@gmail.com");
  const [password, setPassword] = useState("");
  // event form
  const [ev, setEv] = useState({ title: "", body: "", kind: "event", pinned: false, is_published: true, media_url: "", bg_color: "", bg_media: false });
  const [evFile, setEvFile] = useState<File | null>(null);
  // guest login form
  const [gc, setGc] = useState({ label: "", expires_at: "", code: "", plan_code: "", credits: "", unlimited_credits: false });

  const isAdmin = Boolean(me?.user.is_admin || me?.user.is_superuser || me?.user.email?.toLowerCase() === "vinutnaik60@gmail.com");

  const reload = useCallback(async () => {
    const [s, u, e, p, pl, g] = await Promise.all([
      api<AdminStats>("/admin/stats"),
      api<{ items: AdminUser[] }>("/admin/users"),
      api<{ items: AdminEvent[] }>("/admin/events"),
      api<{ permissions: Permission[] }>("/admin/permissions"),
      api<{ items: Plan[] }>("/admin/plans"),
      api<{ items: GuestCodeItem[] }>("/admin/guest-codes").catch(() => ({ items: [] as GuestCodeItem[] })),
    ]);
    setStats(s); setUsers(u.items); setEvents(e.items); setPerms(p.permissions); setPlans(pl.items); setGuestCodes(g.items);
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    reload().catch((e) => setErr(e.message || "Failed to load admin data"));
  }, [isAdmin, reload]);

  // ---- not logged in: admin login ----
  if (loading) return <div className="grid h-screen place-items-center"><Spinner className="h-8 w-8" /></div>;
  if (!me) {
    return (
      <div className="grid min-h-screen place-items-center bg-slate-50 px-4 dark:bg-slate-950">
        <Card className="w-full max-w-sm">
          <CardHeader title="Admin login" subtitle="FIDLEADS · /Vinut" />
          <form
            className="space-y-3"
            onSubmit={async (e) => {
              e.preventDefault(); setErr(null); setBusy(true);
              try { await login(email.trim(), password); }
              catch (err) { setErr(err instanceof Error ? err.message : "Login failed"); }
              finally { setBusy(false); }
            }}
          >
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="admin email" />
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="password" />
            {err && <p className="text-sm text-red-600">{err}</p>}
            <Button type="submit" className="w-full" loading={busy}>Log in</Button>
          </form>
        </Card>
      </div>
    );
  }

  // ---- logged in but not admin ----
  if (!isAdmin) {
    return (
      <div className="grid min-h-screen place-items-center bg-slate-50 px-4 dark:bg-slate-950">
        <Card className="w-full max-w-md text-center">
          <ShieldCheck className="mx-auto mb-3 h-10 w-10 text-slate-400" />
          <h1 className="text-lg font-semibold text-slate-900 dark:text-white">Not an admin</h1>
          <p className="mt-1 text-sm text-slate-500">{me.user.email} doesn't have admin access.</p>
          <div className="mt-4 flex justify-center gap-2">
            <Button variant="secondary" onClick={() => void logout()}>Log out</Button>
            <Navigate to="/app" replace />
          </div>
        </Card>
      </div>
    );
  }

  const patchUser = async (id: string, body: Record<string, unknown>) => {
    try { await api(`/admin/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }); push("success", "Updated"); await reload(); }
    catch (e) { push("error", e instanceof Error ? e.message : "Update failed"); }
  };

  const createGuestCode = async (e: React.FormEvent) => {
    e.preventDefault(); setGcBusy(true);
    try {
      await api("/admin/guest-codes", {
        method: "POST",
        body: JSON.stringify({
          label: gc.label || undefined,
          expires_at: gc.expires_at ? new Date(gc.expires_at).toISOString() : undefined,
          code: gc.code || undefined,
          plan_code: gc.unlimited_credits ? undefined : gc.plan_code || undefined,
          credits: gc.unlimited_credits || gc.plan_code ? undefined : gc.credits ? Number(gc.credits) : undefined,
          unlimited_credits: gc.unlimited_credits,
        }),
      });
      push("success", "Guest access code created");
      setGc({ label: "", expires_at: "", code: "", plan_code: "", credits: "", unlimited_credits: false });
      await reload();
    } catch (err) { push("error", err instanceof Error ? err.message : "Create failed"); }
    finally { setGcBusy(false); }
  };

  const revokeGuestCode = async (id: string) => {
    try { await api(`/admin/guest-codes/${id}`, { method: "DELETE" }); await reload(); }
    catch (err) { push("error", err instanceof Error ? err.message : "Revoke failed"); }
  };

  const createEvent = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true);
    try {
      const fd = new FormData();
      fd.append("title", ev.title); fd.append("body", ev.body); fd.append("kind", ev.kind);
      fd.append("pinned", String(ev.pinned)); fd.append("is_published", String(ev.is_published));
      if (ev.media_url) fd.append("media_url", ev.media_url);
      if (ev.bg_color) fd.append("bg_color", ev.bg_color);
      fd.append("bg_media", String(ev.bg_media));
      if (evFile) fd.append("file", evFile);
      await api("/admin/events", { method: "POST", formData: fd });
      push("success", "Event published"); setEv({ title: "", body: "", kind: "event", pinned: false, is_published: true, media_url: "", bg_color: "", bg_media: false }); setEvFile(null);
      await reload();
    } catch (err) { push("error", err instanceof Error ? err.message : "Create failed"); }
    finally { setBusy(false); }
  };

  return (
    <div className="min-h-screen bg-slate-50 px-4 py-6 sm:px-6 dark:bg-slate-950">
      <div className="mx-auto max-w-6xl space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900 dark:text-white">
              <ShieldCheck className="h-6 w-6 text-brand-600" /> Admin · /Vinut
            </h1>
            <p className="text-sm text-slate-500">{me.user.email}</p>
          </div>
          <Button variant="ghost" onClick={() => void logout()}>Log out</Button>
        </div>

        {err && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40">{err}</p>}

        {/* stats */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatCard label="Total users" value={stats?.total_users ?? "—"} icon={<Users className="h-4 w-4" />} />
          <StatCard label="Logged in today" value={stats?.logged_in_today ?? "—"} icon={<LogIn className="h-4 w-4" />} />
          <StatCard label="Currently online" value={stats?.currently_online ?? "—"} icon={<Activity className="h-4 w-4" />} hint={`active ≤ ${Math.round((stats?.online_window_seconds ?? 300) / 60)} min`} />
          <StatCard label="Total logins" value={stats?.total_logins ?? "—"} icon={<KeyRound className="h-4 w-4" />} hint={`${stats?.failed_logins ?? 0} failed`} />
        </div>

        {/* admin permissions */}
        <Card>
          <CardHeader title="Your admin access" subtitle="What a platform admin can do" />
          <ul className="grid gap-2 sm:grid-cols-2">
            {perms.map((p) => (
              <li key={p.key} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                <p className="text-sm font-medium text-slate-900 dark:text-white">{p.label}</p>
                <p className="text-xs text-slate-500">{p.detail}</p>
              </li>
            ))}
          </ul>
        </Card>

        {/* users */}
        <Card padded={false}>
          <div className="p-5"><CardHeader title={`Users (${users.length})`} subtitle="plan · access · last login · IP · manage" /></div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs uppercase tracking-wider text-slate-500 dark:bg-slate-900/50">
                <tr>
                  <th className="px-3 py-2">User</th><th className="px-3 py-2">Plan</th><th className="px-3 py-2">Role</th>
                  <th className="px-3 py-2">Status</th><th className="px-3 py-2">Last login</th><th className="px-3 py-2">Location</th><th className="px-3 py-2">Last IP</th>
                  <th className="px-3 py-2">Logins</th><th className="px-3 py-2">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        {u.online && <span className="h-2 w-2 rounded-full bg-emerald-500" title="online" />}
                        <div><p className="font-medium text-slate-900 dark:text-white">{u.full_name}</p><p className="text-xs text-slate-500">{u.email}</p></div>
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <select
                        className="input h-8 py-0 text-xs"
                        value={u.plan_code ?? ""}
                        onChange={(e) => patchUser(u.id, { plan_code: e.target.value })}
                      >
                        <option value="" disabled>{u.plan_name ?? "no plan"}</option>
                        {plans.map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
                      </select>
                    </td>
                    <td className="px-3 py-2"><Badge tone="neutral">{u.role ?? "—"}</Badge></td>
                    <td className="px-3 py-2">
                      {u.is_active ? <Badge tone="success">active</Badge> : <Badge tone="danger">suspended</Badge>}
                      {u.is_admin && <Badge tone="brand" className="ml-1">admin</Badge>}
                    </td>
                    <td className="px-3 py-2 text-xs text-slate-500">{fmt(u.last_login_at)}</td>
                    <td className="px-3 py-2 text-xs text-slate-600 dark:text-slate-400" title="Resolved from the login IP">
                      {u.last_login_location ?? "—"}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-slate-500">{u.last_ip ?? "—"}</td>
                    <td className="px-3 py-2 text-xs">{u.login_count}</td>
                    <td className="px-3 py-2">
                      <div className="flex flex-wrap gap-1">
                        <Button size="sm" variant="outline" onClick={() => patchUser(u.id, { is_active: !u.is_active })}>{u.is_active ? "Suspend" : "Activate"}</Button>
                        <Button size="sm" variant="outline" onClick={() => patchUser(u.id, { is_admin: !u.is_admin })}>{u.is_admin ? "Revoke admin" : "Make admin"}</Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {users.length === 0 && <p className="p-5 text-sm text-slate-500">No users.</p>}
          </div>
        </Card>

        {/* guest login codes */}
        <Card>
          <CardHeader title="Guest login · one-time access codes" subtitle="Temporary account + expiry · credit plan or unlimited · shown on the login page" />
          <form className="mb-4 space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800" onSubmit={createGuestCode}>
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <input className="input h-9 flex-1" placeholder="Label (e.g. 'Trial for Acme')" value={gc.label} onChange={(e) => setGc({ ...gc, label: e.target.value })} />
              <label className="flex items-center gap-1.5">
                <span className="text-slate-600 dark:text-slate-400">Expires</span>
                <input type="datetime-local" className="input h-9" required value={gc.expires_at} onChange={(e) => setGc({ ...gc, expires_at: e.target.value })} />
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <input className="input h-9 w-44 font-mono uppercase" placeholder="Custom code (optional)" value={gc.code} onChange={(e) => setGc({ ...gc, code: e.target.value })} maxLength={32} />
              {!gc.unlimited_credits && (
                <>
                  <select className="input h-9 w-auto py-0" value={gc.plan_code} onChange={(e) => setGc({ ...gc, plan_code: e.target.value })} title="Credit plan">
                    <option value="">custom credits / plan…</option>
                    {plans.map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
                  </select>
                  {!gc.plan_code && (
                    <input type="number" min={0} className="input h-9 w-32" placeholder="Credits" value={gc.credits} onChange={(e) => setGc({ ...gc, credits: e.target.value })} />
                  )}
                </>
              )}
              <label className="flex items-center gap-1" title="Unlimited credits for this guest">
                <input type="checkbox" checked={gc.unlimited_credits} onChange={(e) => setGc({ ...gc, unlimited_credits: e.target.checked })} /> unlimited credits
              </label>
            </div>
            <Button type="submit" loading={gcBusy}><KeyRound className="h-4 w-4" /> Create guest code</Button>
          </form>

          {guestCodes.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-slate-50 text-left text-xs uppercase tracking-wider text-slate-500 dark:bg-slate-900/50">
                  <tr>
                    <th className="px-3 py-2">Code</th><th className="px-3 py-2">Label</th><th className="px-3 py-2">Credits</th>
                    <th className="px-3 py-2">Expires</th><th className="px-3 py-2">Status</th><th className="px-3 py-2"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {guestCodes.map((c) => (
                    <tr key={c.id}>
                      <td className="px-3 py-2 font-mono font-semibold text-slate-900 dark:text-white">{c.code}</td>
                      <td className="px-3 py-2 text-xs text-slate-500">{c.label ?? "—"}</td>
                      <td className="px-3 py-2 text-xs">
                        {c.unlimited_credits ? "unlimited" : c.plan_code ? `plan: ${c.plan_code}` : c.credits != null ? c.credits : "free"}
                      </td>
                      <td className="px-3 py-2 text-xs text-slate-500">{fmt(c.expires_at)}</td>
                      <td className="px-3 py-2">
                        {c.used_at ? <Badge tone="neutral">used</Badge>
                          : !c.is_active ? <Badge tone="danger">revoked</Badge>
                          : <Badge tone="success">active</Badge>}
                      </td>
                      <td className="px-3 py-2">
                        {c.is_active && !c.used_at && (
                          <Button size="sm" variant="outline" onClick={() => void revokeGuestCode(c.id)}>Revoke</Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {/* events */}
        <Card>
          <CardHeader title="Daily news & events" subtitle="Admin-published · image / video / audio · shown on user Home" />
          <form className="mb-4 space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800" onSubmit={createEvent}>
            <input className="input" placeholder="Title" value={ev.title} onChange={(e) => setEv({ ...ev, title: e.target.value })} required maxLength={255} />
            <textarea className="input min-h-[70px]" placeholder="Body / details" value={ev.body} onChange={(e) => setEv({ ...ev, body: e.target.value })} />
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <select className="input h-9 w-auto py-0" value={ev.kind} onChange={(e) => setEv({ ...ev, kind: e.target.value })}>
                <option value="event">event</option><option value="news">news</option>
              </select>
              <label className="flex items-center gap-1"><input type="checkbox" checked={ev.pinned} onChange={(e) => setEv({ ...ev, pinned: e.target.checked })} /> pinned</label>
              <label className="flex items-center gap-1"><input type="checkbox" checked={ev.is_published} onChange={(e) => setEv({ ...ev, is_published: e.target.checked })} /> published</label>
            </div>
            <input className="input" placeholder="External media URL (optional — image/video/audio link)" value={ev.media_url} onChange={(e) => setEv({ ...ev, media_url: e.target.value })} />
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <label className="flex items-center gap-2">
                <span className="text-slate-600 dark:text-slate-400">Background color</span>
                <input
                  type="color"
                  value={/^#[0-9a-fA-F]{6}$/.test(ev.bg_color) ? ev.bg_color : "#ffffff"}
                  onChange={(e) => setEv({ ...ev, bg_color: e.target.value })}
                  className="h-8 w-12 cursor-pointer rounded border border-slate-200 bg-white p-0.5 dark:border-slate-700 dark:bg-slate-900"
                  title="Card background color on the user Home"
                />
                {ev.bg_color && (
                  <button type="button" className="text-xs text-slate-400 hover:text-slate-600" onClick={() => setEv({ ...ev, bg_color: "" })}>
                    clear
                  </button>
                )}
              </label>
              <label className="flex items-center gap-1" title="Use the uploaded/linked image or video as the card background">
                <input type="checkbox" checked={ev.bg_media} onChange={(e) => setEv({ ...ev, bg_media: e.target.checked })} /> media as background
              </label>
            </div>
            <input type="file" accept="image/*,video/*,audio/*" onChange={(e) => setEvFile(e.target.files?.[0] ?? null)} />
            <Button type="submit" loading={busy}><CalendarPlus className="h-4 w-4" /> Add event</Button>
          </form>
          {events.length === 0 ? (
            <EmptyState title="No events yet" description="Add daily news or an event above." />
          ) : (
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {events.map((e) => (
                <li key={e.id} className="flex items-start justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="font-medium text-slate-900 dark:text-white">{e.title}</p>
                    <p className="text-xs text-slate-500">{e.kind}{e.media_kind ? ` · ${e.media_kind}` : ""}{!e.is_published ? " · draft" : ""}{e.pinned ? " · pinned" : ""}</p>
                    {e.body && <p className="mt-1 text-sm text-slate-500">{e.body}</p>}
                  </div>
                  <Button size="sm" variant="danger" onClick={async () => { await api(`/admin/events/${e.id}`, { method: "DELETE" }); push("success", "Deleted"); await reload(); }}>
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-3 text-xs text-slate-400"><Save className="mr-1 inline h-3 w-3" />Edits reload automatically.</p>
        </Card>
      </div>
    </div>
  );
}
