import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./client";

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState<number | null>(null);
  const [loading, setLoading] = useState(Boolean(path));

  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    setError("");
    try {
      const payload = await api<T>(path);
      setData(payload);
      setStatus(200);
    } catch (err) {
      setError((err as Error).message);
      setStatus(err instanceof ApiError ? err.status : 500);
    } finally {
      setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    reload();
  }, [reload]);

  return { data, error, status, loading, reload };
}
