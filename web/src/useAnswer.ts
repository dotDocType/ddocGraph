import { useEffect, useState } from "react";
import { type ApiError, get } from "./api";

export type Params = Record<string, string | string[]>;

/** The answer to a GET. When the question changes, the last answer stays until the next one arrives. */
export function useAnswer<T>(path: string, params: Params, attempt = 0) {
  const key = JSON.stringify([path, params, attempt]);
  const [answer, setAnswer] = useState<{ key: string; data?: T; error?: ApiError }>();
  useEffect(() => {
    const [asked, values] = JSON.parse(key) as [string, Params];
    const request = new AbortController();
    get<T>(asked, values, request.signal).then(
      (data) => !request.signal.aborted && setAnswer({ key, data }),
      (error: ApiError) =>
        !request.signal.aborted && setAnswer((last) => ({ key, error, ...(last?.data && { data: last.data }) })),
    );
    return () => request.abort();
  }, [key]);
  const isCurrent = answer?.key === key;
  return { data: answer?.data, error: isCurrent ? answer.error : undefined, loading: !isCurrent };
}
