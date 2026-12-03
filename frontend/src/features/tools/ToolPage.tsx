/**
 * Reusable tool page template.
 * Every tool in FIDLEADS renders through this component:
 * description → input → configuration → run → progress → results →
 * warnings → downloads → processing history.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  FileText,
  Play,
  History as HistoryIcon,
  Upload,
  XCircle,
} from "lucide-react";
import clsx from "clsx";
import { api, downloadFile, ApiError } from "../../lib/api";
import { formatNumber, formatDuration, timeAgo } from "../../lib/format";
import type { Job, JobResults, Tool, ToolConfigField } from "../../lib/types";
import { useToast } from "../../components/ui/feedback";
import { Badge, Button, Card, CardHeader, EmptyState, ProgressBar, Skeleton, Spinner } from "../../components/ui/primitives";
import { Checkbox, Field, Input, Textarea, Toggle } from "../../components/ui/form";
import { Table, Tabs, Td } from "../../components/ui/data";

const statusTone: Record<string, "success" | "info" | "warning" | "danger" | "neutral"> = {
  completed: "success",
  running: "info",
  queued: "neutral",
  failed: "danger",
  canceled: "warning",
};

export default function ToolPage() {
  const { toolId } = useParams();
  const { push } = useToast();

  const [tool, setTool] = useState<Tool | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [inputTab, setInputTab] = useState<"text" | "file">("text");
  const [inputText, setInputText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [results, setResults] = useState<JobResults | null>(null);
  const [history, setHistory] = useState<Job[]>([]);
  const pollRef = useRef<number | null>(null);
  // localStorage key remembering this tool's last active job across refreshes.
  const lastKey = `fidleads_last_job_${toolId}`;

  // ---- staged progress log ------------------------------------------------
  // Timestamped lines appended only on real signals: the run request being in
  // flight, the 202 response (queue + batch counts), status transitions seen
  // by polling, and 25% milestones. Rendered from the moment "Start
  // processing" is clicked, so a slow upload / parse / queue never looks like
  // a hang.
  const [log, setLog] = useState<{ id: number; at: number; text: string; active: boolean }[]>([]);
  const logSeqRef = useRef(0);
  const logStartRef = useRef(Date.now());
  const phaseRef = useRef("");
  const milestoneRef = useRef(0);
  const logTimersRef = useRef<number[]>([]);
  // Clock tick keeps the active line's elapsed time moving while the run POST
  // is in flight (no job polling yet to trigger re-renders).
  const [clock, setClock] = useState(Date.now());

  const pushLog = useCallback((text: string, active = false) => {
    setLog((prev) => [
      ...prev.map((e) => (e.active ? { ...e, active: false } : e)),
      { id: ++logSeqRef.current, at: Date.now(), text, active },
    ]);
  }, []);

  const clearLogTimers = useCallback(() => {
    for (const t of logTimersRef.current) window.clearTimeout(t);
    logTimersRef.current = [];
  }, []);

  const resetLog = useCallback(() => {
    clearLogTimers();
    setLog([]);
    logSeqRef.current = 0;
    logStartRef.current = Date.now();
    phaseRef.current = "";
    milestoneRef.current = 0;
  }, [clearLogTimers]);

  useEffect(() => {
    if (!busy && job?.status !== "queued" && job?.status !== "running") return;
    const id = window.setInterval(() => setClock(Date.now()), 500);
    return () => window.clearInterval(id);
  }, [busy, job?.status]);

  // ---- load tool definition + history ------------------------------------
  useEffect(() => {
    if (!toolId) return;
    setLoadError(null);
    setTool(null);
    api<Tool>(`/tools/${toolId}`)
      .then((t) => {
        setTool(t);
        const defaults: Record<string, unknown> = {};
        for (const [key, field] of Object.entries(t.config_schema)) {
          if (field.default !== undefined) defaults[key] = field.default;
        }
        setConfig(defaults);
      })
      .catch((e) => setLoadError(e.message));
    api<{ items: Job[] }>(`/jobs?tool=${toolId}&limit=50`)
      .then((d) => setHistory(d.items))
      .catch(() => setHistory([]));
  }, [toolId]);

  // ---- polling ------------------------------------------------------------
  const fetchJob = useCallback(async (id: string) => {
    try {
      const j = await api<Job>(`/jobs/${id}`);
      setJob(j);
      if (j.status === "completed") {
        // Stop polling first: a failed results fetch must not leave the
        // interval running forever.
        if (pollRef.current) window.clearInterval(pollRef.current);
        pollRef.current = null;
        try {
          const r = await api<JobResults>(`/jobs/${id}/results?limit=100`);
          setResults(r);
        } catch {
          push("error", "Job finished but results could not be loaded.");
        }
      } else if (j.status === "failed" || j.status === "canceled") {
        if (pollRef.current) window.clearInterval(pollRef.current);
        pollRef.current = null;
        if (j.status === "failed") push("error", j.error || "Processing failed.");
      }
    } catch {
      /* transient polling error */
    }
  }, [push]);

  useEffect(() => {
    return () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
    };
  }, []);

  const startPolling = useCallback(
    (id: string) => {
      if (pollRef.current) window.clearInterval(pollRef.current);
      pollRef.current = window.setInterval(() => void fetchJob(id), 1200);
    },
    [fetchJob]
  );

  // ---- staged progress log: job status transitions ------------------------
  useEffect(() => {
    if (!job) return;
    const phase: string =
      job.status === "running" ? (job.progress > 0 ? "processing" : "starting") : job.status;
    if (phase !== phaseRef.current) {
      phaseRef.current = phase;
      milestoneRef.current = Math.floor(job.progress / 25);
      if (phase === "queued") {
        pushLog(
          `Queued — ${job.total_records.toLocaleString("en-IN")} records split into ${job.batch_count} batch${job.batch_count === 1 ? "" : "es"}.`
        );
      } else if (phase === "starting") {
        pushLog("Worker picked up the job — processing batches…");
      } else if (phase === "processing") {
        pushLog(
          `Processing… ${formatNumber(job.processed_records)} / ${formatNumber(job.total_records)} records (${job.progress}%).`
        );
      } else if (phase === "completed") {
        pushLog(`Completed — ${formatNumber(job.processed_records)} records ready to download.`);
      } else if (phase === "failed") {
        pushLog(job.error || "Processing failed.");
      } else if (phase === "canceled") {
        pushLog("Job canceled.");
      }
      return;
    }
    if (job.status === "running" && job.progress > 0) {
      const milestone = Math.floor(job.progress / 25);
      if (milestone > milestoneRef.current) {
        milestoneRef.current = milestone;
        pushLog(
          `${milestone * 25}% — ${formatNumber(job.processed_records)} / ${formatNumber(job.total_records)} records done.`
        );
      }
    }
  }, [job, pushLog]);

  // ---- run ----------------------------------------------------------------
  const lineCount = useMemo(
    () => inputText.split("\n").filter((l) => l.trim()).length,
    [inputText]
  );

  const run = async () => {
    if (!tool) return;
    if (inputTab === "text" && lineCount === 0) {
      push("error", "Paste at least one record to process.");
      return;
    }
    if (inputTab === "file" && !file) {
      push("error", "Choose a file to upload.");
      return;
    }
    if (inputTab === "text" && tool.input.max_lines && lineCount > tool.input.max_lines) {
      push(
        "error",
        `Input has ${lineCount.toLocaleString("en-IN")} records — this tool accepts up to ${tool.input.max_lines.toLocaleString("en-IN")} per run. Split it into smaller files.`
      );
      return;
    }
    if (
      inputTab === "file" &&
      file &&
      tool.max_upload_mb &&
      file.size > tool.max_upload_mb * 1024 * 1024
    ) {
      push(
        "error",
        `File is ${(file.size / 1048576).toFixed(1)} MB — the limit is ${tool.max_upload_mb} MB.`
      );
      return;
    }
    setBusy(true);
    setResults(null);
    setJob(null);
    resetLog();
    // Stage 1 — request in flight: upload + server-side parse/queue.
    pushLog(
      inputTab === "file" && file
        ? `Uploading ${file.name} (${(file.size / 1048576).toFixed(1)} MB)…`
        : `Sending ${formatNumber(lineCount)} record${lineCount === 1 ? "" : "s"} to the server…`,
      true
    );
    // Real follow-ups for the phase the server is actually in while the POST
    // is still open (parse → credit check → batch insert).
    logTimersRef.current.push(
      window.setTimeout(
        () =>
          pushLog(
            "Parsing input and building batches on the server — large files can take a minute…",
            true
          ),
        3000
      ),
      window.setTimeout(
        () =>
          pushLog(
            "Still working — keep this tab open; queueing up to 1M records can take a while.",
            true
          ),
        15000)
    );
    try {
      const fd = new FormData();
      fd.append("config", JSON.stringify(config));
      if (inputTab === "text") fd.append("input_text", inputText);
      else if (file) fd.append("file", file);
      const res = await api<{ job: Job; message: string }>(`/tools/${tool.id}/run`, {
        method: "POST",
        formData: fd,
      });
      clearLogTimers();
      // Handle case where res.job is missing or null
      if (!res?.job) {
        pushLog(res?.message || "Job creation failed — no job returned.");
        push("error", res?.message || "Job creation failed — no job returned.");
        setBusy(false);
        return;
      }
      // Stage 2 — accepted: real numbers straight from the 202 response.
      pushLog(
        `Queued — ${res.job.total_records.toLocaleString("en-IN")} records split into ${res.job.batch_count} batch${res.job.batch_count === 1 ? "" : "es"}.`
      );
      phaseRef.current = "queued";
      milestoneRef.current = 0;
      setJob(res.job);
      try { localStorage.setItem(lastKey, res.job.id); } catch { /* private mode */ }
      push("info", res.message);
      setBusy(false);
      startPolling(res.job.id);
    } catch (e) {
      clearLogTimers();
      const msg = e instanceof ApiError || e instanceof Error ? e.message : "Run failed.";
      pushLog(msg);
      setBusy(false);
      push("error", msg);
    }
  };

  // ---- restore active job across refreshes --------------------------------
  // Jobs are persisted server-side; re-open the last active job (+results) on
  // mount and re-attach polling if it's still running, so a refresh never
  // loses work. History (all jobs, from the DB) stays available regardless.
  useEffect(() => {
    if (!toolId) return;
    let saved: string | null = null;
    try { saved = localStorage.getItem(`fidleads_last_job_${toolId}`); } catch { /* ignore */ }
    if (!saved) return;
    let cancelled = false;
    void (async () => {
      try {
        const j = await api<Job>(`/jobs/${saved}`);
        if (cancelled) return;
        setJob(j);
        if (j.status === "completed") {
          const r = await api<JobResults>(`/jobs/${saved}/results?limit=100`);
          if (!cancelled) setResults(r);
        } else if (j.status === "queued" || j.status === "running") {
          startPolling(j.id);
        }
      } catch {
        try { localStorage.removeItem(`fidleads_last_job_${toolId}`); } catch { /* ignore */ }
      }
    })();
    return () => { cancelled = true; };
  }, [toolId, startPolling]);

  const cancel = async () => {
    if (!job) return;
    try {
      const j = await api<Job>(`/jobs/${job.id}/cancel`, { method: "POST" });
      setJob(j);
      push("info", "Job canceled.");
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Cancel failed.");
    }
  };

  const download = async (format: "csv" | "json" | "xlsx") => {
    if (!job) return;
    try {
      await downloadFile(
        `/jobs/${job.id}/download?format=${format}`,
        `${job.tool}-${job.id.slice(0, 8)}.${format}`
      );
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Download failed.");
    }
  };

  const loadFromHistory = (h: Job) => {
    setResults(null);
    resetLog();
    setJob(h);
    try { localStorage.setItem(lastKey, h.id); } catch { /* ignore */ }
    if (h.status === "completed") {
      void api<JobResults>(`/jobs/${h.id}/results?limit=100`).then(setResults).catch(() => null);
    } else if (h.status === "queued" || h.status === "running") {
      startPolling(h.id);
    }
  };

  // ---- render states ------------------------------------------------------
  if (loadError) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-6 w-6" />}
        title="Tool not available yet"
        description={loadError}
        action={
          <Link to="/app" className="text-sm font-medium text-brand-600 hover:underline">
            Back to overview
          </Link>
        }
      />
    );
  }

  if (!tool) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-20 w-full" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-72 lg:col-span-2" />
          <Skeleton className="h-72" />
        </div>
        <div className="flex justify-center">
          <Spinner />
        </div>
      </div>
    );
  }

  const running = job?.status === "queued" || job?.status === "running";

  return (
    <div className="space-y-5 animate-fade-in">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            to={`/app/modules/${tool.module}`}
            className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
          >
            <ArrowLeft className="h-4 w-4" /> {tool.module.replace(/-/g, " ")}
          </Link>
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-bold text-slate-900 dark:text-white">{tool.name}</h2>
            <Badge tone="success">Live</Badge>
            <Badge tone="neutral">{tool.credits_per_record} credit / record</Badge>
          </div>
          <p className="mt-1.5 max-w-3xl text-sm text-slate-500 dark:text-slate-400">
            {tool.description}
          </p>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        {/* ------------------------------------------------------ Left: input + config */}
        <div className="space-y-5 lg:col-span-2">
          <Card>
            <CardHeader
              title="1 · Input"
              subtitle="Paste records (one per line) or upload a CSV / TSV / TXT / JSON file."
            />
            <Tabs
              tabs={[
                { id: "text", label: "Paste text" },
                { id: "file", label: "Upload file" },
              ]}
              active={inputTab}
              onChange={(id) => setInputTab(id as "text" | "file")}
            />
            <div className="mt-4">
              {inputTab === "text" ? (
                <>
                  <Textarea
                    rows={8}
                    placeholder={tool.input.placeholder ?? "one record per line\nanother record\n…"}
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                  />
                  <p className="mt-1.5 text-xs text-slate-400">
                    {formatNumber(lineCount)} record{lineCount === 1 ? "" : "s"} detected
                    {tool.input.max_lines
                      ? ` — up to ${formatNumber(tool.input.max_lines)} per run`
                      : ""}
                  </p>
                  {tool.input.max_lines > 0 && lineCount > tool.input.max_lines && (
                    <p className="mt-1 text-xs font-medium text-red-500">
                      Over the {formatNumber(tool.input.max_lines)}-record limit — split this
                      input before starting.
                    </p>
                  )}
                </>
              ) : (
                <div
                  className={clsx(
                    "flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-8 text-center transition",
                    file
                      ? "border-brand-400 bg-brand-50/50 dark:bg-brand-500/5"
                      : "border-slate-300 hover:border-brand-400 dark:border-slate-700"
                  )}
                >
                  <Upload className="mb-2 h-6 w-6 text-slate-400" />
                  {file ? (
                    <>
                      <p className="text-sm font-medium text-slate-700 dark:text-slate-200">
                        {file.name}
                      </p>
                      <p className="mt-0.5 text-xs text-slate-400">
                        {(file.size / 1024).toFixed(1)} KB
                      </p>
                      <button
                        onClick={() => setFile(null)}
                        className="mt-2 text-xs font-medium text-red-500 hover:underline"
                      >
                        Remove
                      </button>
                    </>
                  ) : (
                    <>
                      <p className="text-sm text-slate-600 dark:text-slate-300">
                        Drop a file here or browse
                      </p>
                      <input
                        type="file"
                        accept=".csv,.tsv,.txt,.json,.xlsx"
                        className="mt-3 block w-full max-w-xs text-xs text-slate-500 file:mr-3 file:rounded-md file:border-0 file:bg-brand-600 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-white hover:file:bg-brand-700"
                        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                      />
                      <p className="mt-2 text-[11px] text-slate-400">
                        Max {tool.max_upload_mb ?? 95} MB · .csv .tsv .txt .json .xlsx
                        {tool.input.max_lines
                          ? ` · up to ${formatNumber(tool.input.max_lines)} records`
                          : ""}
                      </p>
                    </>
                  )}
                </div>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="2 · Configuration"
              subtitle="Options are applied by the processing engine for every record."
            />
            <div className="grid gap-4 sm:grid-cols-2">
              {Object.entries(tool.config_schema).map(([key, field]) => (
                <ConfigField
                  key={key}
                  fieldKey={key}
                  field={field}
                  value={config[key]}
                  onChange={(v) => setConfig((c) => ({ ...c, [key]: v }))}
                />
              ))}
            </div>
          </Card>

          {/* Run */}
          <div className="flex flex-wrap items-center gap-3">
            <Button size="lg" onClick={() => void run()} loading={busy} disabled={running}>
              <Play className="h-4 w-4" />
              Start processing
            </Button>
            {inputTab === "text" && lineCount > 0 && (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                ≈ {formatNumber(lineCount)} credits will be consumed on completion
              </span>
            )}
          </div>

          {/* Progress + staged log */}
          {(busy || job || log.length > 0) && (
            <Card>
              <CardHeader
                title="3 · Processing"
                subtitle={
                  job
                    ? `Job ${job.id.slice(0, 8)} · ${job.batch_count} batch${job.batch_count === 1 ? "" : "es"}`
                    : busy
                      ? "Starting your run…"
                      : "Run status"
                }
                action={
                  <Badge tone={job ? (statusTone[job.status] ?? "neutral") : busy ? "info" : "danger"}>
                    {job ? job.status : busy ? "starting" : "error"}
                  </Badge>
                }
              />
              <div className="space-y-3">
                {job && (
                  <>
                    <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                      <span>
                        {formatNumber(job.processed_records)} / {formatNumber(job.total_records)} records
                      </span>
                      <span className="tabular-nums font-medium">{job.progress}%</span>
                    </div>
                    <ProgressBar
                      value={job.progress}
                      tone={job.status === "failed" ? "warning" : job.status === "completed" ? "success" : "brand"}
                    />
                    {job.started_at && (
                      <div className="mt-2 text-xs text-slate-400 dark:text-slate-500">
                        {job.status === "running" && (
                          <span>{formatDuration(Date.now() - new Date(job.started_at).getTime())}</span>
                        )}
                        {job.finished_at && job.status !== "running" && (
                          <span>{formatDuration(new Date(job.finished_at).getTime() - new Date(job.started_at).getTime())}</span>
                        )}
                      </div>
                    )}
                  </>
                )}

                {/* Staged log: every line is a real signal, timestamped from click. */}
                {log.length > 0 && (
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-900/60">
                    <p className="mb-2 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                      Progress log
                    </p>
                    <ul className="space-y-1.5">
                      {log.map((e) => (
                        <li key={e.id} className="flex items-baseline gap-2 font-mono text-[11px]">
                          <span className="w-12 shrink-0 tabular-nums text-slate-400">
                            +{((e.at - logStartRef.current) / 1000).toFixed(1)}s
                          </span>
                          <span
                            className={clsx(
                              "flex flex-wrap items-center gap-1.5",
                              e.active
                                ? "font-medium text-brand-600 dark:text-brand-400"
                                : /\b(fail|error|exceed|invalid)\b/i.test(e.text)
                                  ? "text-red-600 dark:text-red-400"
                                  : "text-slate-600 dark:text-slate-300"
                            )}
                          >
                            {e.active && <Spinner className="h-3 w-3" />}
                            <span>{e.text}</span>
                            {e.active && (
                              <span className="tabular-nums text-slate-400">
                                {formatDuration(clock - e.at).replace(" elapsed", "")}
                              </span>
                            )}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {job?.status === "failed" && (
                  <div className="flex items-start gap-2 rounded-lg bg-red-50 p-3 text-xs text-red-700 dark:bg-red-500/10 dark:text-red-300">
                    <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>{job.error || "The job failed. Please try again."}</span>
                  </div>
                )}
                {job?.status === "completed" && (
                  <div className="flex items-start gap-2 rounded-lg bg-emerald-50 p-3 text-xs text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      Completed — {formatNumber(job.processed_records)} records processed
                      {job.credits_consumed > 0 && ` · ${job.credits_consumed} credits used`}
                      {job.failed_records > 0 && ` · ${job.failed_records} failed`}
                      .
                    </span>
                  </div>
                )}
                {running && (
                  <div>
                    <Button variant="outline" size="sm" onClick={() => void cancel()}>
                      Cancel job
                    </Button>
                  </div>
                )}
              </div>
            </Card>
          )}

          {/* Results */}
          {job?.status === "completed" && results && (
            <Card>
              <CardHeader
                title="4 · Results"
                subtitle={`Showing ${Math.min(results.items.length, results.total)} of ${formatNumber(results.total)} rows`}
                action={
                  <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => void download("csv")}>
                      <Download className="h-3.5 w-3.5" /> CSV
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => void download("xlsx")}>
                      <Download className="h-3.5 w-3.5" /> Excel
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => void download("json")}>
                      <Download className="h-3.5 w-3.5" /> JSON
                    </Button>
                  </div>
                }
              />
              {results.items.length === 0 ? (
                <EmptyState title="No rows produced" description="The job completed with an empty output." />
              ) : (
                <Table columns={results.columns}>
                  {results.items.map((row, i) => (
                    <tr key={i} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                      {results.columns.map((col) => (
                        <Td key={col} className="max-w-[280px] truncate">
                          {row[col] === null || row[col] === undefined
                            ? "—"
                            : typeof row[col] === "object"
                              ? JSON.stringify(row[col])
                              : String(row[col])}
                        </Td>
                      ))}
                    </tr>
                  ))}
                </Table>
              )}
            </Card>
          )}
        </div>

        {/* ------------------------------------------------------ Right: history */}
        <div className="space-y-5">
          <Card>
            <CardHeader
              title="Processing history"
              subtitle="Previous runs of this tool"
              action={<HistoryIcon className="h-4 w-4 text-slate-400" />}
            />
            {history.length === 0 ? (
              <p className="py-4 text-center text-sm text-slate-500">
                No runs yet — your jobs will appear here.
              </p>
            ) : (
              <ul className="space-y-2">
                {history.map((h) => (
                  <li key={h.id}>
                    <button
                      onClick={() => loadFromHistory(h)}
                      className={`w-full rounded-lg border p-3 text-left transition ${
                        job?.id === h.id
                          ? "border-brand-400 bg-brand-50/60 dark:border-brand-500/50 dark:bg-brand-500/10"
                          : "border-slate-200 hover:border-brand-300 dark:border-slate-800 dark:hover:border-brand-500/40"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <Badge tone={statusTone[h.status] ?? "neutral"}>{h.status}</Badge>
                        <span className="text-[11px] text-slate-400">{timeAgo(h.created_at)}</span>
                      </div>
                      <p className="mt-1.5 truncate text-xs font-medium text-slate-700 dark:text-slate-200">
                        {formatNumber(h.total_records)} records · {h.progress}%
                      </p>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card className="bg-slate-50 dark:bg-slate-900/60">
            <div className="flex items-start gap-2.5">
              <FileText className="mt-0.5 h-4 w-4 shrink-0 text-brand-500" />
              <div className="text-xs leading-relaxed text-slate-600 dark:text-slate-400">
                <p className="font-semibold text-slate-700 dark:text-slate-200">How it works</p>
                <p className="mt-1">
                  Your input is split into batches, queued as tasks, processed by workers
                  and merged into one report. Every step is tracked with task IDs and
                  attempt logs.
                </p>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

/** Renders one configuration field from the tool's config schema. */
function ConfigField({
  fieldKey,
  field,
  value,
  onChange,
}: {
  fieldKey: string;
  field: ToolConfigField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  if (field.type === "multiselect") {
    const selected = Array.isArray(value) ? (value as string[]) : [];
    return (
      <div className="sm:col-span-2">
        <span className="label">{field.label}</span>
        <div className="grid gap-2 rounded-lg border border-slate-200 p-3 sm:grid-cols-2 lg:grid-cols-3 dark:border-slate-800">
          {field.options?.map((opt) => (
            <Checkbox
              key={opt.value}
              label={opt.label}
              checked={selected.includes(opt.value)}
              onChange={(e) =>
                onChange(
                  e.target.checked
                    ? [...selected, opt.value]
                    : selected.filter((s) => s !== opt.value)
                )
              }
            />
          ))}
        </div>
        <p className="mt-1 text-xs text-slate-400">
          {selected.length} operation{selected.length === 1 ? "" : "s"} selected — applied
          in order, in a single pass.
        </p>
      </div>
    );
  }

  if (field.type === "boolean") {
    return (
      <div className="flex items-center pt-6">
        <Toggle checked={Boolean(value)} onChange={onChange} label={field.label} />
      </div>
    );
  }

  if (field.type === "number") {
    return (
      <Field label={field.label}>
        <Input
          type="number"
          min={field.min}
          max={field.max}
          value={value === undefined || value === null ? "" : String(value)}
          onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))}
        />
      </Field>
    );
  }

  return (
    <Field label={field.label}>
      <Input
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}
