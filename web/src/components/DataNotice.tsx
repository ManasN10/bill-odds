// Shown on every page while the forecasts rest on provisional data: the state's hourly bill
// file set the as-of day because its nightly history file was not current yet (D-58 option B).
// The wording is the owner's, from config/site.yaml via meta.json. A server component, so the
// notice is in the HTML with JavaScript off.
export function DataNotice({ text }: { text: string }) {
  return (
    <div role="note" aria-label="Data notice" className="border-b border-amber-200 bg-amber-50 text-amber-950">
      <p className="mx-auto max-w-5xl px-4 py-2 text-sm">{text}</p>
    </div>
  );
}
