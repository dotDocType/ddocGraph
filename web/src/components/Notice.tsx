import type { ReactNode } from "react";

/** A message above the map, with the one thing to do about it. */
export function Notice({ children, action, onAction }: { children: ReactNode; action: string; onAction(): void }) {
  return (
    <div className="notice" role="status">
      <p>{children}</p>
      <button type="button" className="button" onClick={onAction}>
        {action}
      </button>
    </div>
  );
}
