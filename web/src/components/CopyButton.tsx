import { useEffect, useState } from "react";
import { useTexts } from "../language";

/** Copies `text`; the label tells the outcome for a moment. */
export function CopyButton({ text, label }: { text: string; label?: string }) {
  const t = useTexts();
  const [outcome, setOutcome] = useState<"copied" | "copyRefused">();
  useEffect(() => {
    if (!outcome) return;
    const timer = setTimeout(() => setOutcome(undefined), 2000);
    return () => clearTimeout(timer);
  }, [outcome]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setOutcome("copied");
    } catch {
      setOutcome("copyRefused");
    }
  }
  return (
    <button type="button" className="button" title={text} onClick={copy}>
      {outcome ? t[outcome] : (label ?? t.copy)}
    </button>
  );
}
