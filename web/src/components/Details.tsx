import { useEffect, useRef, type ReactNode } from "react";
import { useTexts } from "../language";

interface Props {
  isOver: boolean; // over a narrow page, instead of beside the map
  subject: string; // what the panel is about; "" before there is a map
  canClear: boolean; // something is selected
  onClose(): void;
  children: ReactNode;
}

/** The panel beside the map; on a narrow page, a dialog that gives the focus back when it closes. */
export function Details({ isOver, subject, canClear, onClose, children }: Props) {
  const t = useTexts();
  const panel = useRef<HTMLElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const last = useRef(subject);

  useEffect(() => {
    if (isOver && !dialog.current!.open) dialog.current!.showModal();
  }, [isOver]);

  // A link inside the panel replaces its content; without this the keyboard would start at the top of the page.
  useEffect(() => {
    if (last.current && last.current !== subject && document.activeElement === document.body) {
      (dialog.current ?? panel.current)?.focus();
    }
    if (last.current !== subject) (dialog.current ?? panel.current)?.scrollTo?.(0, 0);
    last.current = subject;
  }, [subject]);

  if (!isOver) {
    return (
      <aside className="details" aria-label={t.details} ref={panel} tabIndex={-1}>
        {canClear && (
          <button type="button" className="button close" onClick={onClose}>
            {t.clearSelection}
          </button>
        )}
        {children}
      </aside>
    );
  }
  return (
    <dialog className="details" aria-label={t.details} ref={dialog} tabIndex={-1} onClose={onClose}>
      <button type="button" className="button close" onClick={() => dialog.current!.close()}>
        {t.close}
      </button>
      {children}
    </dialog>
  );
}
