/** User Home — right after nav when logged in.
 *
 * Structure mirrors the portfolio home: a full-height hero pinned with
 * `position: sticky` while the sections below (news/events, workspace)
 * slide OVER it — pure CSS, no scroll listeners.
 *
 * Section 1: sticky hero (welcome + scroll hint).
 * Section 2: daily news + events (admin-published; image/video/audio),
 *            full-viewport width/height, rounded top sliding over hero.
 * Section 3: Workspace (smooth collapse, opaque bg so it also covers hero).
 */
import { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import {
  ArrowDown,
  CalendarDays,
  ChevronDown,
  ChevronUp,
  Newspaper,
  Pin,
} from "lucide-react";
import clsx from "clsx";
import { api } from "../../lib/api";
import { Card } from "../../components/ui/primitives";
import { groups } from "../../components/Sidebar";

interface EventItem {
  id: string;
  title: string;
  body: string | null;
  kind: string;
  media_kind: string | null;
  media_url: string | null;
  bg_color: string | null;
  bg_media: boolean;
  pinned: boolean;
  published_at: string | null;
  created_at: string | null;
}

function MediaView({ e, tall }: { e: EventItem; tall?: boolean }) {
  if (!e.media_url) return null;
  const height = tall ? "h-[46vh] min-h-[280px]" : "max-h-72";
  if (e.media_kind === "image")
    return <img src={e.media_url} alt={e.title} className={clsx("w-full rounded-xl object-cover", height)} />;
  if (e.media_kind === "video")
    return <video src={e.media_url} controls className={clsx("w-full rounded-xl object-cover", height)} />;
  if (e.media_kind === "audio") return <audio src={e.media_url} controls className="w-full" />;
  // Unknown kind — still try an image so media never silently disappears.
  return <img src={e.media_url} alt={e.title} className={clsx("w-full rounded-xl object-cover", height)} />;
}

export default function Home() {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(true);

  useEffect(() => {
    api<{ items: EventItem[] }>("/events")
      .then((d) => setEvents(d.items))
      .catch(() => setEvents([]))
      .finally(() => setLoading(false));
  }, []);

  return (
    // Full-bleed wrapper: cancels <main> padding so hero/news span edge to edge.
    // Also the sticky containing block for the hero below.
    <div className="-mx-4 -mt-6 sm:-mx-6">
      {/* ---------------- HERO (sticky — sections slide over it) ---------------- */}
      <section
        id="home"
        aria-label="Home"
        className="sticky top-14 z-0 flex h-[calc(100vh-3.5rem)] min-h-[560px] flex-col items-center justify-center overflow-hidden bg-gradient-to-b from-brand-50/80 via-slate-50 to-slate-50 text-center dark:from-slate-950 dark:via-slate-950 dark:to-slate-900"
      >
        <span className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white/80 px-4 py-1.5 text-xs font-semibold uppercase tracking-wider text-slate-600 backdrop-blur dark:border-slate-700 dark:bg-slate-900/80 dark:text-slate-300">
          <Newspaper className="h-3.5 w-3.5 text-brand-600 dark:text-brand-400" />
          FIDLEADS · Daily briefing
        </span>
        <h1 className="mt-5 max-w-3xl px-4 text-4xl font-black leading-tight tracking-tight text-slate-900 sm:text-5xl dark:text-white">
          News &amp; events from <span className="text-brand-600 dark:text-brand-400">your team</span>
        </h1>
        <p className="mt-4 max-w-xl px-4 text-sm text-slate-500 sm:text-base dark:text-slate-400">
          Everything published by your admins, in one place. Scroll down to read the latest, then jump into your Workspace.
        </p>
        <a
          href="#news"
          className="mt-8 inline-flex flex-col items-center gap-1.5 text-xs font-medium text-slate-400 transition hover:text-brand-600 dark:hover:text-brand-400"
        >
          Scroll for today&apos;s news
          <span className="flex h-9 w-6 items-start justify-center rounded-full border-2 border-slate-300 pt-1.5 dark:border-slate-600">
            <ArrowDown className="h-3.5 w-3.5 animate-bounce" />
          </span>
        </a>
      </section>

      {/* ---------------- NEWS & EVENTS (full width/height, slides over hero) ---------------- */}
      <section
        id="news"
        aria-label="Daily news and events"
        className="relative z-10 min-h-[calc(100vh-3.5rem)] rounded-t-[28px] bg-white px-4 pb-10 pt-10 shadow-[0_-24px_60px_rgba(15,23,42,0.35)] sm:px-6 dark:bg-slate-950"
      >
        <div className="mb-6 flex items-center gap-3">
          <span className="h-8 w-1.5 rounded bg-brand-600 dark:bg-brand-400" />
          <h2 className="text-xl font-bold uppercase tracking-tight text-slate-900 sm:text-2xl dark:text-white">
            Daily news &amp; events
          </h2>
          <span className="ml-auto text-xs font-medium text-slate-400">
            {loading ? "Loading…" : `${events.length} published`}
          </span>
        </div>

        {loading ? (
          <div className="grid h-40 place-items-center">
            <div className="h-6 w-6 animate-spin rounded-full border-2 border-brand-500 border-t-transparent" />
          </div>
        ) : events.length === 0 ? (
          <Card className="mx-auto max-w-md text-center">
            <CalendarDays className="mx-auto mb-2 h-8 w-8 text-slate-300" />
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">No news yet</p>
            <p className="text-xs text-slate-500">Admins can add daily news and events (image / video / audio).</p>
          </Card>
        ) : (
          <div className="space-y-6">
            {events.map((e, i) => (
              <article
                key={e.id}
                className={clsx(
                  "relative grid overflow-hidden rounded-2xl border border-slate-200 dark:border-slate-800",
                  e.bg_media ? "min-h-[60vh]" : "bg-slate-50 dark:bg-slate-900/60",
                  "lg:grid-cols-2" // full-width row; media + text side by side
                )}
                style={e.bg_color ? { background: e.bg_color } : undefined}
              >
                {/* bg-media mode: uploaded/linked image/video covers the whole card */}
                {e.bg_media && e.media_url && (e.media_kind === "image" || e.media_kind === "video") && (
                  <div className="pointer-events-none absolute inset-0 z-0" aria-hidden>
                    {e.media_kind === "image" ? (
                      <img src={e.media_url} alt="" className="h-full w-full object-cover" />
                    ) : (
                      <video src={e.media_url} autoPlay muted loop playsInline className="h-full w-full object-cover" />
                    )}
                    <div className="absolute inset-0 bg-gradient-to-t from-black/75 via-black/30 to-black/10" />
                  </div>
                )}
                {/* Media: full height of the row (image / video / audio / fallback) */}
                {!(e.bg_media && e.media_url && (e.media_kind === "image" || e.media_kind === "video")) && (
                <div className={clsx("relative z-10 min-h-[280px]", i % 2 === 1 && "lg:order-2")}>
                  {e.media_url ? (
                    <div className="h-full">
                      <MediaView e={e} tall />
                    </div>
                  ) : (
                    <div className="flex h-full min-h-[280px] items-center justify-center bg-gradient-to-br from-brand-100 to-slate-100 dark:from-brand-500/10 dark:to-slate-800">
                      <Newspaper className="h-14 w-14 text-brand-500/50" />
                    </div>
                  )}
                  {e.pinned && (
                    <span className="absolute left-3 top-3 inline-flex items-center gap-1 rounded-full bg-brand-600 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide text-white shadow">
                      <Pin className="h-3 w-3" /> Pinned
                    </span>
                  )}
                </div>
                )}

                {/* Text */}
                <div
                  className={clsx(
                    "relative z-10 flex flex-col justify-center p-5 sm:p-7",
                    e.bg_media && e.media_url && (e.media_kind === "image" || e.media_kind === "video") && "text-white"
                  )}
                >
                  <p className={clsx("text-[11px] font-semibold uppercase tracking-widest",
                    e.bg_media && e.media_url ? "text-white/80" : "text-slate-400")}>
                    {e.kind} · {new Date(e.published_at ?? e.created_at ?? "").toLocaleDateString(undefined, {
                      year: "numeric",
                      month: "short",
                      day: "numeric",
                    })}
                  </p>
                  <h3 className={clsx("mt-2 text-xl font-bold sm:text-2xl",
                    e.bg_media && e.media_url ? "text-white" : "text-slate-900 dark:text-white")}>{e.title}</h3>
                  {e.body && (
                    <p className={clsx("mt-3 whitespace-pre-line text-sm leading-relaxed",
                      e.bg_media && e.media_url ? "text-white/90" : "text-slate-600 dark:text-slate-300")}>
                      {e.body}
                    </p>
                  )}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* ---------------- WORKSPACE (also opaque — covers hero while scrolling) ---------------- */}
      <section
        id="workspace"
        aria-label="Workspace"
        className="relative z-10 space-y-3 bg-white px-4 pb-6 pt-8 sm:px-6 dark:bg-slate-950"
      >
        <button
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center justify-between rounded-lg border border-slate-200 px-4 py-2.5 text-left dark:border-slate-800"
          aria-expanded={open}
        >
          <span className="flex items-center gap-2 font-semibold text-slate-900 dark:text-white">
            Workspace <span className="text-xs font-normal text-slate-400">Overview · Intelligence · Data · Automation · Account</span>
          </span>
          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>

        {/* smooth grid collapse */}
        <div className={clsx("grid transition-all duration-300 ease-in-out", open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0")}>
          <div className="min-h-0 overflow-hidden">
            <div className="space-y-5">
              {groups.map((g) => (
                <div key={g.title}>
                  <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{g.title}</p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
                    {g.items.map((item) => {
                      const Icon = item.icon;
                      return (
                        <NavLink key={item.id} to={item.path} end={item.path === "/app"} className="card flex items-center gap-2 p-3 transition hover:border-brand-500">
                          <Icon className="h-4 w-4 shrink-0 text-brand-600" />
                          <span className="truncate text-sm font-medium text-slate-800 dark:text-slate-200">{item.label}</span>
                        </NavLink>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
