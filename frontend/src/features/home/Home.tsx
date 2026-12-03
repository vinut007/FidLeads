/** User Home — right after nav when logged in.
 * Section 1: daily news + events (admin-published; image/video/audio).
 * Section 2 (scroll down): Workspace. Smooth collapse, never overlaps Home.
 */
import { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { CalendarDays, ChevronDown, ChevronUp, Newspaper } from "lucide-react";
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
  pinned: boolean;
  published_at: string | null;
  created_at: string | null;
}

function MediaView({ e }: { e: EventItem }) {
  if (!e.media_url) return null;
  if (e.media_kind === "image") return <img src={e.media_url} alt={e.title} className="mt-3 max-h-72 w-full rounded-lg object-cover" />;
  if (e.media_kind === "video") return <video src={e.media_url} controls className="mt-3 max-h-72 w-full rounded-lg" />;
  if (e.media_kind === "audio") return <audio src={e.media_url} controls className="mt-3 w-full" />;
  return null;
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
    <div className="space-y-8">
      {/* ---------------- HOME ---------------- */}
      <section id="home" aria-label="Home" className="space-y-4">
        <div className="flex items-center gap-2">
          <Newspaper className="h-5 w-5 text-brand-600" />
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Home</h1>
        </div>
        <p className="text-sm text-slate-500">Daily news &amp; events from your team. Scroll down for your Workspace.</p>

        {loading ? (
          <div className="grid h-24 place-items-center"><div className="h-5 w-5 animate-spin rounded-full border-2 border-brand-500 border-t-transparent" /></div>
        ) : events.length === 0 ? (
          <Card className="text-center">
            <CalendarDays className="mx-auto mb-2 h-8 w-8 text-slate-300" />
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">No news yet</p>
            <p className="text-xs text-slate-500">Admins can add daily news and events (image / video / audio).</p>
          </Card>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            {events.map((e) => (
              <Card key={e.id} className="flex flex-col">
                {e.pinned && <span className="mb-1 text-[10px] font-semibold uppercase text-brand-600">Pinned</span>}
                <h3 className="font-semibold text-slate-900 dark:text-white">{e.title}</h3>
                <p className="text-[11px] uppercase tracking-wider text-slate-400">{e.kind} · {new Date(e.published_at ?? e.created_at ?? "").toLocaleDateString()}</p>
                {e.body && <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{e.body}</p>}
                <MediaView e={e} />
              </Card>
            ))}
          </div>
        )}
      </section>

      {/* ---------------- WORKSPACE ---------------- */}
      <section id="workspace" aria-label="Workspace" className="space-y-3">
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

        {/* smooth grid collapse — never overlaps Home */}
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
