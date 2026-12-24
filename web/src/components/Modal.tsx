"use client";
// A modal on the native <dialog> element: showModal() makes the rest of the page inert, moves
// focus into the dialog, closes on Escape and returns focus to the button that opened it.
import { useRef } from "react";

export function Modal({
  trigger,
  title,
  children,
  triggerClassName,
  onOpen,
}: {
  trigger: React.ReactNode;
  title: string;
  children: React.ReactNode;
  triggerClassName: string;
  onOpen?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const close = () => ref.current?.close();
  const id = `dialog-${title.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  return (
    <>
      <button type="button" className={triggerClassName} aria-haspopup="dialog" onClick={() => {
          ref.current?.showModal();
          onOpen?.();
        }}
      >
        {trigger}
      </button>
      <dialog
        ref={ref}
        aria-labelledby={id}
        className="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-lg p-0 text-slate-900 shadow-xl backdrop:bg-slate-900/40"
        onClick={(e) => e.target === ref.current && close()}
      >
        <div className="space-y-4 p-5">
          <div className="flex items-start justify-between gap-4">
            <h2 id={id} className="text-lg font-semibold">
              {title}
            </h2>
            <button type="button" onClick={close} className="rounded px-2 text-xl leading-none text-slate-600 hover:bg-slate-100" aria-label="Close">
              ×
            </button>
          </div>
          {children}
        </div>
      </dialog>
    </>
  );
}
