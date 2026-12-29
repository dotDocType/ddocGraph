import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { get, type Freshness, type Status } from "./api";
import { readState, writeState, type ScreenState } from "./url";

const STATUS_EVERY = 30_000; // ms

/** The state of the screen, kept in the address. */
export function useScreenState() {
  const [state, setState] = useState(() => readState(location.search));
  useEffect(() => {
    const onPopState = () => setState(readState(location.search));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  function change(next: Partial<ScreenState>, step: "replace" | "push" = "replace") {
    const changed = { ...state, ...next };
    history[`${step}State`](null, "", writeState(changed) || location.pathname);
    setState(changed);
  }
  return [state, change] as const;
}

/** Whether the window has at least this width in px. */
export function useWidth(least: number): boolean {
  const query = useMemo(() => window.matchMedia(`(min-width: ${least}px)`), [least]);
  const [wide, setWide] = useState(query.matches);
  useEffect(() => {
    const onChange = () => setWide(query.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, [query]);
  return wide;
}

/** The status, asked again while the page is visible, and whether a newer build than `buildId` exists. */
export function useStatus(buildId: string | undefined) {
  const [status, setStatus] = useState<Status>();
  const [isRebuilt, setRebuilt] = useState(false);
  const shown = useRef(buildId);
  const ask = useCallback(() => {
    if (document.hidden) return;
    const asked = shown.current;
    get<Status>("/api/status", {}).then(
      (answer) => {
        setStatus(answer);
        // Another map may have arrived meanwhile; then this answer says nothing about it.
        if (asked === shown.current) setRebuilt(asked !== undefined && asked !== answer.build_id);
      },
      () => undefined, // the map says what is wrong
    );
  }, []);
  useEffect(() => {
    ask();
    const timer = setInterval(ask, STATUS_EVERY);
    document.addEventListener("visibilitychange", ask);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", ask);
    };
  }, [ask]);
  useEffect(() => {
    shown.current = buildId;
    setRebuilt(false);
    if (buildId) ask(); // the build may have changed since the last look
  }, [buildId, ask]);
  useEffect(() => {
    if (status) document.title = `${status.project} - ddocGraph`;
  }, [status]);
  return { status, ask, isRebuilt };
}

/** Whether files changed since the build; it walks the repository, so it starts after the map. */
export function useFreshness(isReady: boolean, attempt: number) {
  const [answer, setAnswer] = useState<Freshness | "pending" | "failed">();
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (!isReady) return;
    const request = new AbortController();
    setAnswer("pending");
    get<Freshness>("/api/freshness", {}, request.signal).then(
      setAnswer,
      () => !request.signal.aborted && setAnswer("failed"),
    );
    return () => request.abort();
  }, [isReady, attempt, round]);
  return [answer, () => setRound((n) => n + 1)] as const;
}
