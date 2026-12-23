// While a bill page not prerendered at build is rendered on its first visit (D-51): the page's
// outline, so the layout does not jump when the content arrives.
export default function Loading() {
  return (
    <div className="space-y-6" role="status" aria-label="Loading the bill">
      <div className="h-4 w-40 animate-pulse rounded bg-slate-200" />
      <div className="h-8 w-3/4 animate-pulse rounded bg-slate-200" />
      <div className="h-28 animate-pulse rounded-lg bg-slate-100" />
      <div className="h-40 animate-pulse rounded-lg bg-slate-100" />
      <span className="sr-only">Loading…</span>
    </div>
  );
}
