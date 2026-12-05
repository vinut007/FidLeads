/** Premium public landing page. */
import { Link } from "react-router-dom";
import {
  ArrowRight,
  Check,
  Code2,
  Database,
  Layers,
  Lock,
  Rocket,
  ShieldCheck,
  Sparkles,
  Upload,
  Zap,
} from "lucide-react";
import { moduleIcons } from "../../lib/icons";

const MODULES = [
  { id: "business-intelligence", name: "Business Intelligence", desc: "Find, count, map and analyze businesses by location and industry." },
  { id: "lead-generation", name: "Lead Generation", desc: "Discover companies and websites, extract public contact data at scale." },
  { id: "lead-discovery", name: "Lead Discovery", desc: "Find prospects, decision makers and company lists from the public web." },
  { id: "email-intelligence", name: "Email Intelligence", desc: "Syntax, domain, MX and risk scoring with bulk list cleaning." },
  { id: "phone-intelligence", name: "Phone Intelligence", desc: "Validate, standardize and classify phone numbers globally." },
  { id: "text-intelligence", name: "Text Intelligence", desc: "Mojibake repair, Unicode cleaning, accents, emoji and quality scoring." },
  { id: "job-intelligence", name: "Job Intelligence", desc: "Extract, normalize and classify job titles, skills and seniority." },
  { id: "company-intelligence", name: "Company Intelligence", desc: "Enrich, standardize and deduplicate company records." },
  { id: "data-extraction", name: "Data Extraction", desc: "Pull text, tables and structured data from files and websites." },
  { id: "file-conversion", name: "File Conversion", desc: "CSV, JSON, Excel, Parquet, XML — convert, split and merge." },
  { id: "ai-intelligence", name: "AI Intelligence", desc: "Language detection, sentiment, NER, summaries and translation." },
  { id: "data-analytics", name: "Data Analytics", desc: "Profile datasets, score quality, detect outliers, report." },
  { id: "distributed-processing", name: "Distributed Processing", desc: "Parallel batches with workers, retries and live progress." },
  { id: "workflow-automation", name: "Workflow Automation", desc: "Multi-step pipelines, schedules, history and recovery." },
  { id: "developer-api", name: "Developer API", desc: "REST APIs, API keys, webhooks and usage analytics." },
  { id: "saas-management", name: "SaaS Management", desc: "Auth, subscriptions, credits, teams, RBAC and audit logs." },
];

const PLANS = [
  { code: "free", name: "Free", price: 0, credits: "100 credits / month", features: ["1 project", "Text Cleaner", "Community support"], highlight: false },
  { code: "starter", name: "Starter", price: 999, credits: "5,000 credits / month", features: ["3 projects", "Email & phone validation", "File conversion", "Email support"], highlight: false },
  { code: "pro", name: "Pro", price: 4599, credits: "30,000 credits / month", features: ["Unlimited projects", "All intelligence modules", "Workflow automation", "API access", "Priority support"], highlight: true },
  { code: "business", name: "Business", price: 9999, credits: "80,000 credits / month", features: ["Team roles & audit logs", "Distributed processing", "Webhooks", "Dedicated support"], highlight: false },
  { code: "enterprise", name: "Enterprise", price: -1, credits: "Custom limits", features: ["Custom SLA", "SSO & advanced RBAC", "On-prem / VPC options"], highlight: false },
];

const STEPS = [
  { icon: Upload, title: "1 · Upload or paste", desc: "Drop CSV, JSON or text files — or paste records directly. Files are validated before any work starts." },
  { icon: Layers, title: "2 · Run the pipeline", desc: "Your data flows through composable operations — mojibake, accents, validation, enrichment — as tracked background jobs." },
  { icon: Rocket, title: "3 · Download or call the API", desc: "Export CSV / JSON / Excel with a full processing report, or automate everything through the REST API." },
];

function Logo({ size = 32 }: { size?: number }) {
  return (
    <span
      className="flex items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-purple-600 font-bold text-white"
      style={{ width: size, height: size, fontSize: size * 0.45 }}
    >
      F
    </span>
  );
}

export default function Landing() {
  return (
    <div className="min-h-screen bg-white text-slate-800 dark:bg-slate-950 dark:text-slate-200">
      {/* ---------------------------------------------------------- Navbar */}
      <header className="sticky top-0 z-40 border-b border-slate-200/70 bg-white/80 backdrop-blur dark:border-slate-800/70 dark:bg-slate-950/80">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6">
          <Link to="/" className="flex items-center gap-2.5">
            <Logo />
            <span className="text-lg font-bold tracking-tight text-slate-900 dark:text-white">
              FIDLEADS
            </span>
          </Link>
          <nav className="hidden items-center gap-7 text-sm font-medium text-slate-600 md:flex dark:text-slate-300">
            <a href="#modules" className="hover:text-brand-600 dark:hover:text-brand-400">Modules</a>
            <a href="#pipeline" className="hover:text-brand-600 dark:hover:text-brand-400">One-shot cleaning</a>
            <a href="#how" className="hover:text-brand-600 dark:hover:text-brand-400">How it works</a>
            <a href="#pricing" className="hover:text-brand-600 dark:hover:text-brand-400">Pricing</a>
          </nav>
          <div className="flex items-center gap-2">
            <Link
              to="/login"
              className="hidden rounded-lg px-4 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 sm:block dark:text-slate-300 dark:hover:bg-slate-800"
            >
              Sign in
            </Link>
            <Link
              to="/register"
              className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white shadow-sm shadow-brand-600/30 hover:bg-brand-700"
            >
              Start free
            </Link>
          </div>
        </div>
      </header>

      {/* ------------------------------------------------------------ Hero */}
      <section className="relative overflow-hidden">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(99,102,241,0.18),transparent_55%)] dark:bg-[radial-gradient(ellipse_at_top,rgba(99,102,241,0.28),transparent_55%)]" />
        <div className="relative mx-auto max-w-7xl px-4 pb-16 pt-16 text-center sm:px-6 sm:pt-24">
          <span className="inline-flex items-center gap-2 rounded-full border border-brand-200 bg-brand-50 px-3.5 py-1.5 text-xs font-semibold text-brand-700 dark:border-brand-500/30 dark:bg-brand-500/10 dark:text-brand-300">
            <Sparkles className="h-3.5 w-3.5" />
            Phase 1 live · 16 modules shipping incrementally
          </span>
          <h1 className="mx-auto mt-6 max-w-4xl text-4xl font-extrabold tracking-tight text-slate-900 sm:text-6xl dark:text-white">
            Business intelligence & data automation,
            <span className="bg-gradient-to-r from-brand-500 via-purple-500 to-fuchsia-500 bg-clip-text text-transparent">
              {" "}
              in one platform
            </span>
          </h1>
          <p className="mx-auto mt-5 max-w-2xl text-base leading-relaxed text-slate-600 sm:text-lg dark:text-slate-400">
            Discover businesses, generate leads, validate emails and phones, clean broken
            Unicode text and process entire datasets — through a premium dashboard or a
            single REST API.
          </p>
          <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
            <Link
              to="/register"
              className="inline-flex h-12 items-center gap-2 rounded-xl bg-brand-600 px-7 text-sm font-semibold text-white shadow-lg shadow-brand-600/30 hover:bg-brand-700"
            >
              Create free workspace <ArrowRight className="h-4 w-4" />
            </Link>
            <a
              href="#pricing"
              className="inline-flex h-12 items-center gap-2 rounded-xl border border-slate-300 px-7 text-sm font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-900"
            >
              View pricing · GST included
            </a>
          </div>

          <dl className="mx-auto mt-14 grid max-w-3xl grid-cols-2 gap-6 sm:grid-cols-4">
            {[
              ["15", "modules"],
              ["1", "cleaning pipeline"],
              ["₹0", "to start"],
              ["100%", "server-verified payments"],
            ].map(([value, label]) => (
              <div key={label}>
                <dt className="text-3xl font-bold text-slate-900 dark:text-white">{value}</dt>
                <dd className="mt-1 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  {label}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </section>

      {/* --------------------------------------------------- One-shot demo */}
      <section id="pipeline" className="mx-auto max-w-7xl px-4 pb-20 sm:px-6">
        <div className="grid items-center gap-10 rounded-3xl border border-slate-200 bg-slate-50 p-8 sm:p-12 lg:grid-cols-2 dark:border-slate-800 dark:bg-slate-900/50">
          <div>
            <span className="text-xs font-semibold uppercase tracking-widest text-brand-600 dark:text-brand-400">
              One-shot cleaning
            </span>
            <h2 className="mt-3 text-3xl font-bold tracking-tight text-slate-900 dark:text-white">
              Fix mojibake, accents, invisible characters and emoji — in one run
            </h2>
            <p className="mt-4 text-sm leading-relaxed text-slate-600 dark:text-slate-400">
              Every FIDLEADS tool is built from composable operations. Chain them into a
              single pipeline and your messy text comes back clean, scored and reported —
              no need to run five separate tools.
            </p>
            <ul className="mt-6 space-y-2.5">
              {[
                "UTF-8 mojibake repair, repeated up to 3 levels",
                "Accent normalization (strip / compose / NFKD)",
                "Zero-width, BOM and control character removal",
                "Emoji cleaning and whitespace collapsing",
                "Quality score before & after, with recommendations",
              ].map((f) => (
                <li key={f} className="flex items-start gap-2.5 text-sm text-slate-700 dark:text-slate-300">
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
                  {f}
                </li>
              ))}
            </ul>
          </div>
          <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-950">
            <div className="flex items-center gap-1.5 border-b border-slate-100 px-4 py-2.5 dark:border-slate-800">
              <span className="h-2.5 w-2.5 rounded-full bg-red-400" />
              <span className="h-2.5 w-2.5 rounded-full bg-amber-400" />
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
              <span className="ml-2 text-[11px] font-medium text-slate-400">
                POST /api/v1/tools/text-clean/run
              </span>
            </div>
            <pre className="overflow-x-auto p-4 text-[11.5px] leading-relaxed">
              <code className="font-mono">
                <span className="text-slate-400">// input</span>
                {"\n"}
                <span className="text-red-500">"  CrÃ©me brÃ»lÃ©e \u200b great \U0001F35E  "</span>
                {"\n\n"}
                <span className="text-slate-400">// one pipeline, five operations</span>
                {"\n"}
                <span className="text-brand-500">operations</span>: [
                <span className="text-emerald-600 dark:text-emerald-400">"fix_mojibake"</span>,{" "}
                <span className="text-emerald-600 dark:text-emerald-400">"normalize_accents"</span>,{" "}
                <span className="text-emerald-600 dark:text-emerald-400">"remove_invisible"</span>,{" "}
                <span className="text-emerald-600 dark:text-emerald-400">"remove_emoji"</span>,{" "}
                <span className="text-emerald-600 dark:text-emerald-400">"collapse_whitespace"</span>]
                {"\n\n"}
                <span className="text-slate-400">// output · quality 43.6 → 100.0</span>
                {"\n"}
                <span className="text-emerald-600 dark:text-emerald-400">"Creme brulee great"</span>
              </code>
            </pre>
          </div>
        </div>
      </section>

      {/* -------------------------------------------------------- Modules */}
      <section id="modules" className="mx-auto max-w-7xl px-4 pb-20 sm:px-6">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl dark:text-white">
            16 modules. One subscription.
          </h2>
          <p className="mt-4 text-slate-600 dark:text-slate-400">
            From business discovery to workflow automation — everything shares the same
            processing engine, jobs, credits and API.
          </p>
        </div>
        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {MODULES.map((m) => {
            const Icon = moduleIcons[m.id];
            return (
              <div
                key={m.id}
                className="group rounded-2xl border border-slate-200 bg-white p-5 transition hover:-translate-y-0.5 hover:border-brand-300 hover:shadow-lg dark:border-slate-800 dark:bg-slate-900 dark:hover:border-brand-500/40"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-50 text-brand-600 group-hover:bg-brand-600 group-hover:text-white dark:bg-brand-500/10 dark:text-brand-400">
                  <Icon className="h-5 w-5" />
                </div>
                <h3 className="mt-4 text-sm font-semibold text-slate-900 dark:text-white">
                  {m.name}
                </h3>
                <p className="mt-1.5 text-sm leading-relaxed text-slate-500 dark:text-slate-400">
                  {m.desc}
                </p>
              </div>
            );
          })}
        </div>
      </section>

      {/* ----------------------------------------------------- How it works */}
      <section id="how" className="border-y border-slate-200 bg-slate-50 py-20 dark:border-slate-800 dark:bg-slate-900/40">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="mx-auto max-w-2xl text-center">
            <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl dark:text-white">
              Built for real data work
            </h2>
            <p className="mt-4 text-slate-600 dark:text-slate-400">
              Every tool follows the same lifecycle: upload → validate → job → batches →
              workers → merge → report → download.
            </p>
          </div>
          <div className="mt-10 grid gap-6 md:grid-cols-3">
            {STEPS.map((s) => (
              <div key={s.title} className="rounded-2xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
                <s.icon className="h-6 w-6 text-brand-600 dark:text-brand-400" />
                <h3 className="mt-4 text-sm font-semibold text-slate-900 dark:text-white">{s.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-500 dark:text-slate-400">{s.desc}</p>
              </div>
            ))}
          </div>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-x-8 gap-y-3 text-xs font-medium text-slate-500 dark:text-slate-400">
            <span className="flex items-center gap-1.5"><Database className="h-3.5 w-3.5" /> PostgreSQL · Redis-ready</span>
            <span className="flex items-center gap-1.5"><Code2 className="h-3.5 w-3.5" /> OpenAPI docs at /docs</span>
            <span className="flex items-center gap-1.5"><Zap className="h-3.5 w-3.5" /> Background job engine</span>
            <span className="flex items-center gap-1.5"><Lock className="h-3.5 w-3.5" /> Tenant isolation</span>
          </div>
        </div>
      </section>

      {/* --------------------------------------------------------- Pricing */}
      <section id="pricing" className="mx-auto max-w-7xl px-4 py-20 sm:px-6">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl dark:text-white">
            Simple monthly pricing
          </h2>
          <p className="mt-4 text-slate-600 dark:text-slate-400">
            Prices in INR. GST is calculated and shown at checkout — invoices include a
            tax breakdown.
          </p>
        </div>
        <div className="mt-10 grid gap-5 md:grid-cols-3 lg:grid-cols-5">
          {PLANS.map((p) => (
            <div
              key={p.code}
              className={
                p.highlight
                  ? "relative rounded-2xl border-2 border-brand-500 bg-white p-6 shadow-xl shadow-brand-500/10 dark:bg-slate-900"
                  : "rounded-2xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900"
              }
            >
              {p.highlight && (
                <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full bg-brand-600 px-3 py-1 text-[11px] font-bold uppercase tracking-wide text-white">
                  Most popular
                </span>
              )}
              <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                {p.name}
              </h3>
              <p className="mt-3 text-3xl font-extrabold text-slate-900 dark:text-white">
                {p.price < 0 ? "Custom" : p.price === 0 ? "₹0" : `₹${p.price.toLocaleString("en-IN")}`}
                {p.price > 0 && <span className="text-sm font-medium text-slate-400">/mo</span>}
              </p>
              <p className="mt-1 text-xs font-medium text-slate-500 dark:text-slate-400">{p.credits}</p>
              <ul className="mt-4 space-y-2">
                {p.features.map((f) => (
                  <li key={f} className="flex items-start gap-2 text-xs text-slate-600 dark:text-slate-300">
                    <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                    {f}
                  </li>
                ))}
              </ul>
              <Link
                to="/register"
                className={
                  p.highlight
                    ? "mt-6 flex h-10 items-center justify-center rounded-lg bg-brand-600 text-sm font-semibold text-white hover:bg-brand-700"
                    : "mt-6 flex h-10 items-center justify-center rounded-lg border border-slate-300 text-sm font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
                }
              >
                {p.price === 0 ? "Start free" : p.price < 0 ? "Contact sales" : "Get started"}
              </Link>
            </div>
          ))}
        </div>
        <p className="mt-6 text-center text-xs text-slate-400 dark:text-slate-500">
          Pro = ₹4,599/month including applicable GST · Payments verified server-side (Razorpay)
        </p>
      </section>

      {/* ------------------------------------------------------- Compliance */}
      <section className="mx-auto max-w-7xl px-4 pb-20 sm:px-6">
        <div className="rounded-3xl bg-slate-900 p-8 sm:p-12 dark:bg-slate-900">
          <div className="grid gap-8 md:grid-cols-2">
            <div>
              <ShieldCheck className="h-8 w-8 text-brand-400" />
              <h2 className="mt-4 text-2xl font-bold text-white">
                Responsible data collection, by design
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-slate-400">
                FIDLEADS respects robots.txt, site terms and access controls. We never
                bypass logins or CAPTCHAs, we keep provenance and collection timestamps
                for every record, and suppression lists and opt-outs are supported
                throughout.
              </p>
            </div>
            <ul className="grid gap-3 self-center text-sm text-slate-300 sm:grid-cols-2">
              {[
                "Tenant isolation on every table",
                "Hashed API keys & JWT auth",
                "Rate limiting on every endpoint",
                "Audit logs for sensitive actions",
                "GST-ready tax invoices",
                "Email checks: syntax / DNS / MX only — never guaranteed delivery",
              ].map((item) => (
                <li key={item} className="flex items-start gap-2">
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                  {item}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------- CTA */}
      <section className="border-t border-slate-200 py-16 text-center dark:border-slate-800">
        <h2 className="text-3xl font-bold tracking-tight text-slate-900 dark:text-white">
          Ready to turn raw data into leads?
        </h2>
        <p className="mx-auto mt-3 max-w-xl text-slate-600 dark:text-slate-400">
          Create a free workspace — 100 credits every month, no card required.
        </p>
        <Link
          to="/register"
          className="mt-7 inline-flex h-12 items-center gap-2 rounded-xl bg-brand-600 px-8 text-sm font-semibold text-white shadow-lg shadow-brand-600/30 hover:bg-brand-700"
        >
          Get started free <ArrowRight className="h-4 w-4" />
        </Link>
      </section>

      {/* ----------------------------------------------------------- Footer */}
      <footer className="border-t border-slate-200 py-10 dark:border-slate-800">
        <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-4 px-4 sm:flex-row sm:px-6">
          <div className="flex items-center gap-2.5">
            <Logo size={26} />
            <span className="text-sm font-bold text-slate-900 dark:text-white">FIDLEADS</span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            © {new Date().getFullYear()} FIDLEADS · Business Intelligence & Data Automation
          </p>
          <div className="flex gap-5 text-xs font-medium text-slate-500 dark:text-slate-400">
            <a href="#modules" className="hover:text-brand-600">Modules</a>
            <a href="#pricing" className="hover:text-brand-600">Pricing</a>
            <Link to="/login" className="hover:text-brand-600">Sign in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
