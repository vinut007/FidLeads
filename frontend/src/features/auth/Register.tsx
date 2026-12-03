import { FormEvent, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { Building2, KeyRound, Mail, User } from "lucide-react";
import { useAuth } from "../../lib/auth";
import { useToast } from "../../components/ui/feedback";
import { Button, Card } from "../../components/ui/primitives";
import { Field, Input } from "../../components/ui/form";

export default function Register() {
  const { me, register } = useAuth();
  const { push } = useToast();
  const navigate = useNavigate();
  const [form, setForm] = useState({
    full_name: "",
    organization_name: "",
    email: "",
    password: "",
  });
  const [busy, setBusy] = useState(false);

  if (me) return <Navigate to="/app" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (form.password.length < 8) {
      push("error", "Password must be at least 8 characters.");
      return;
    }
    setBusy(true);
    try {
      await register({
        ...form,
        organization_name: form.organization_name || undefined,
      });
      push("success", "Workspace created — welcome to FIDLEADS!");
      navigate("/app", { replace: true });
    } catch (err) {
      push("error", err instanceof Error ? err.message : "Registration failed.");
    } finally {
      setBusy(false);
    }
  };

  const set = (k: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10 dark:bg-slate-950">
      <Card className="w-full max-w-md p-8">
        <Link to="/" className="mb-6 flex items-center justify-center gap-2">
          <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-purple-600 font-bold text-white">
            F
          </span>
          <span className="text-lg font-bold text-slate-900 dark:text-white">FIDLEADS</span>
        </Link>
        <div className="mb-6 text-center">
          <h1 className="text-xl font-bold text-slate-900 dark:text-white">
            Create your workspace
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Free plan included — 100 credits every month.
          </p>
        </div>

        <form onSubmit={submit} className="space-y-4">
          <Field label="Full name" required>
            <div className="relative">
              <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input
                required
                minLength={2}
                className="pl-9"
                placeholder="Ada Founder"
                value={form.full_name}
                onChange={set("full_name")}
              />
            </div>
          </Field>
          <Field label="Workspace name" hint="You can change this later.">
            <div className="relative">
              <Building2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input
                className="pl-9"
                placeholder="Acme Data Labs"
                value={form.organization_name}
                onChange={set("organization_name")}
              />
            </div>
          </Field>
          <Field label="Email address" required>
            <div className="relative">
              <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input
                type="email"
                required
                autoComplete="email"
                className="pl-9"
                placeholder="you@company.com"
                value={form.email}
                onChange={set("email")}
              />
            </div>
          </Field>
          <Field
            label="Password"
            required
            hint="At least 8 characters."
          >
            <div className="relative">
              <KeyRound className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                className="pl-9"
                placeholder="••••••••"
                value={form.password}
                onChange={set("password")}
              />
            </div>
          </Field>
          <Button type="submit" loading={busy} className="w-full" size="lg">
            Create workspace
          </Button>
        </form>

        <p className="mt-6 text-center text-sm text-slate-500 dark:text-slate-400">
          Already have an account?{" "}
          <Link
            to="/login"
            className="font-medium text-brand-600 hover:underline dark:text-brand-400"
          >
            Sign in
          </Link>
        </p>
      </Card>
    </div>
  );
}
