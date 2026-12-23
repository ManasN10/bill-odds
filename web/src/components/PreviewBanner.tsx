// Shown on every page when the data is a local preview (meta.json `preview`), never on published
// forecasts. A server component: the label is in the HTML, so it is there with JavaScript off.
export function PreviewBanner({ note }: { note: string }) {
  return (
    <div role="note" aria-label="Preview" className="border-b border-slate-300 bg-slate-100 text-slate-900">
      <p className="mx-auto max-w-5xl px-4 py-2 text-sm">
        <strong className="mr-1 rounded bg-slate-900 px-1.5 py-0.5 text-xs font-semibold uppercase tracking-wide text-white">
          Preview
        </strong>{" "}
        {sentence(note.replace(/^Preview:\s*/, ""))}
      </p>
    </div>
  );
}

function sentence(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}
