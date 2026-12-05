import { FormEvent, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { BarChart3, KeyRound, Lock, Mail, Sparkles, Zap } from "lucide-react";
import { useAuth } from "../../lib/auth";
import { useToast } from "../../components/ui/feedback";
import { Button, Card } from "../../components/ui/primitives";
import { Field, Input } from "../../components/ui/form";

export default function Login() {
  const { me, login, guestRedeem } = useAuth();
  const { push } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [guestCode, setGuestCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [guestBusy, setGuestBusy] = useState(false);

  if (me) return <Navigate to="/app" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await login(email, password);
      push("success", "Welcome back!");
      navigate((location.state as { from?: string })?.from || "/app", { replace: true });
    } catch (err) {
      push("error", err instanceof Error ? err.message : "Login failed.");
    } finally {
      setBusy(false);
    }
  };

  const submitGuest = async (e: FormEvent) => {
    e.preventDefault();
    setGuestBusy(true);
    try {
      await guestRedeem(guestCode.trim());
      push("success", "Guest session started!");
      navigate((location.state as { from?: string })?.from || "/app", { replace: true });
    } catch (err) {
      push("error", err instanceof Error ? err.message : "Guest login failed.");
    } finally {
      setGuestBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen">
      {/* Brand panel */}
      <div className="relative hidden w-1/2 flex-col justify-between overflow-hidden bg-slate-950 p-12 lg:flex">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,rgba(99,102,241,0.35),transparent_55%),radial-gradient(ellipse_at_bottom_right,rgba(168,85,247,0.25),transparent_55%)]" />
        <Link to="/" className="relative flex items-center gap-2">
          <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-purple-600 font-bold text-white">
            F
          </span>
          <span className="text-lg font-bold text-white">FIDLEADS</span>
        </Link>
        <div className="relative space-y-6">
          <h2 className="text-3xl font-bold leading-snug text-white">
            Business intelligence,
            <br />
            lead generation and
            <br />
            <span className="bg-gradient-to-r from-brand-400 to-purple-400 bg-clip-text text-transparent">
              data automation.
            </span>
          </h2>
          <ul className="space-y-3 text-sm text-slate-300">
            <li className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-brand-400" /> 16 modules, one platform
            </li>
            <li className="flex items-center gap-2">
              <Zap className="h-4 w-4 text-brand-400" /> One-shot cleaning pipelines
            </li>
            <li className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-brand-400" /> Bulk processing with real job tracking
            </li>
          </ul>
        </div>
        <p className="relative text-xs text-slate-500">
          © {new Date().getFullYear()} FIDLEADS. All rights reserved.
        </p>
      </div>

      {/* Form */}
      <div className="flex flex-1 items-center justify-center px-4 py-10">
        <Card className="w-full max-w-md p-8">
          <div className="mb-6">
            <Link to="/" className="mb-6 flex items-center gap-2 lg:hidden">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-purple-600 text-sm font-bold text-white">
                F
              </span>
              <span className="font-bold text-slate-900 dark:text-white">FIDLEADS</span>
            </Link>
            <h1 className="text-xl font-bold text-slate-900 dark:text-white">
              Sign in to your workspace
            </h1>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Welcome back. Enter your credentials below.
            </p>
          </div>

          <form onSubmit={submit} className="space-y-4">
            <Field label="Email address" required>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <Input
                  type="email"
                  required
                  autoComplete="email"
                  className="pl-9"
                  placeholder="you@company.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
            </Field>
            <Field label="Password" required>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <Input
                  type="password"
                  required
                  autoComplete="current-password"
                  className="pl-9"
                  placeholder="••••••••"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            </Field>
            <Button type="submit" loading={busy} className="w-full" size="lg">
              Sign in
            </Button>
          </form>

          <p className="mt-6 text-center text-sm text-slate-500 dark:text-slate-400">
            New to FIDLEADS?{" "}
            <Link
              to="/register"
              className="font-medium text-brand-600 hover:underline dark:text-brand-400"
            >
              Create an account
            </Link>
          </p>

          {/* Guest login — one-time access code issued by an admin */}
          <div className="mt-5 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
            <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-white">
              <KeyRound className="h-4 w-4 text-brand-600" /> Have a guest access code?
            </p>
            <form onSubmit={submitGuest} className="space-y-2">
              <Input
                required
                autoComplete="off"
                placeholder="e.g. AB3D-9K2L or AB3D9K2L"
                value={guestCode}
                onChange={(e) => setGuestCode(e.target.value)}
                className="uppercase tracking-wider"
              />
              <Button type="submit" variant="outline" loading={guestBusy} className="w-full">
                Redeem &amp; enter as guest
              </Button>
              <p className="text-[11px] text-slate-400">
                One-time codes from your admin. Access and credits expire automatically at the set date.
              </p>
            </form>
          </div>
        </Card>
      </div>
    </div>
  );
}
