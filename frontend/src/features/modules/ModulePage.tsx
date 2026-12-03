/** Module page: header + tool cards for one of the 15 modules. */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Construction, Rocket } from "lucide-react";
import { api } from "../../lib/api";
import { moduleIcons } from "../../lib/icons";
import type { ModuleInfo } from "../../lib/types";
import { Badge, Card, EmptyState, Skeleton, Spinner } from "../../components/ui/primitives";

export default function ModulePage() {
  const { moduleId } = useParams();
  const [mod, setMod] = useState<ModuleInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setMod(null);
    setError(null);
    api<ModuleInfo[]>(`/modules`)
      .then((list) => {
        const found = list.find((m) => m.id === moduleId);
        if (found) setMod(found);
        else setError("Module not found.");
      })
      .catch((e) => setError(e.message));
  }, [moduleId]);

  if (error) {
    return (
      <EmptyState
        icon={<ArrowLeft className="h-6 w-6" />}
        title={error}
        description="It may not be part of this release yet."
        action={
          <Link to="/app" className="text-sm font-medium text-brand-600 hover:underline">
            Back to overview
          </Link>
        }
      />
    );
  }

  if (!mod) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-24 w-full" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
        </div>
        <div className="flex justify-center">
          <Spinner />
        </div>
      </div>
    );
  }

  const Icon = moduleIcons[mod.id];
  const live = mod.available_tool_count > 0;

  return (
    <div className="space-y-6 animate-fade-in">
      <Link
        to="/app"
        className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
      >
        <ArrowLeft className="h-4 w-4" /> Overview
      </Link>

      {/* Header */}
      <div className="flex flex-wrap items-start gap-4 rounded-2xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex h-14 w-14 items-center justify-center rounded-xl bg-gradient-to-br from-brand-500 to-purple-600 text-white">
          <Icon className="h-7 w-7" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-bold text-slate-900 dark:text-white">{mod.name}</h2>
            {live ? (
              <Badge tone="success">
                <Rocket className="h-3 w-3" /> Live
              </Badge>
            ) : (
              <Badge tone="warning">
                <Construction className="h-3 w-3" /> Phase {mod.phase}
              </Badge>
            )}
            <Badge tone="neutral">{mod.tools.length} tools</Badge>
          </div>
          <p className="mt-1.5 max-w-2xl text-sm text-slate-500 dark:text-slate-400">
            {mod.description}
          </p>
        </div>
      </div>

      {/* Tools */}
      {mod.tools.length > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {mod.tools.map((tool) => (
            <ToolCard key={tool.id} tool={tool} />
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Construction className="h-6 w-6" />}
          title={`Tools for ${mod.name} arrive in Phase ${mod.phase}`}
          description="The module page, navigation and API contracts are already in place — tools will be enabled here as they ship."
          action={
            <Link
              to="/app"
              className="text-sm font-medium text-brand-600 hover:underline"
            >
              See what's live now →
            </Link>
          }
        />
      )}
    </div>
  );
}

function ToolCard({ tool }: { tool: ModuleInfo["tools"][number] }) {
  const body = (
    <Card className="group flex h-full flex-col transition hover:-translate-y-0.5 hover:border-brand-300 hover:shadow-md dark:hover:border-brand-500/40">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-white">{tool.name}</h3>
        {tool.available ? (
          <Badge tone="success">Ready</Badge>
        ) : (
          <Badge tone="neutral">Phase {tool.phase}</Badge>
        )}
      </div>
      <p className="mt-2 flex-1 text-sm leading-relaxed text-slate-500 dark:text-slate-400">
        {tool.description}
      </p>
      <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 dark:border-slate-800">
        <span className="text-xs text-slate-400">
          {tool.credits_per_record} credit / record
        </span>
        <span
          className={`text-xs font-medium ${tool.available ? "text-brand-600 group-hover:underline dark:text-brand-400" : "text-slate-400"}`}
        >
          {tool.available ? "Open tool →" : `Ships in Phase ${tool.phase}`}
        </span>
      </div>
    </Card>
  );

  return tool.available ? (
    <Link to={`/app/tools/${tool.id}`} className="block h-full">
      {body}
    </Link>
  ) : (
    <div className="h-full cursor-not-allowed opacity-75">{body}</div>
  );
}
