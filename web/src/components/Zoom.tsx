import { createPortal } from "react-dom";
import { useTexts } from "../language";

interface Props {
  tools: HTMLElement | null | undefined; // where the buttons go; null until that place exists
  onOut: (() => void) | undefined; // undefined at the end of the range
  onIn: (() => void) | undefined;
}

export function Zoom({ tools, onOut, onIn }: Props) {
  const t = useTexts();
  const buttons = (
    <div className="zoom" role="group" aria-label={t.zoom}>
      <button type="button" aria-label={t.zoomOut} disabled={!onOut} onClick={onOut}>
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
          <path d="M3 8h10" />
        </svg>
      </button>
      <button type="button" aria-label={t.zoomIn} disabled={!onIn} onClick={onIn}>
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
          <path d="M3 8h10M8 3v10" />
        </svg>
      </button>
    </div>
  );
  return tools ? createPortal(buttons, tools) : tools === undefined && buttons;
}
