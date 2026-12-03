import { Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

export default function NotFound() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-slate-50 px-4 text-center dark:bg-slate-950">
      <p className="text-7xl font-extrabold tracking-tight text-brand-600">404</p>
      <h1 className="text-xl font-semibold text-slate-900 dark:text-white">
        This page doesn't exist
      </h1>
      <p className="max-w-sm text-sm text-slate-500 dark:text-slate-400">
        The link may be broken, or the page has been moved.
      </p>
      <Link
        to="/"
        className="mt-2 inline-flex items-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700"
      >
        <ArrowLeft className="h-4 w-4" /> Back to home
      </Link>
    </div>
  );
}
