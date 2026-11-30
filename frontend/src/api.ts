export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch("/api" + path, init);
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail ?? detail; } catch { /* ignore */ }
    throw Object.assign(new Error(String(detail)), { status: r.status });
  }
  return r.json();
}
export const put = (p: string, body: unknown) =>
  api(p, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const post = (p: string, body?: unknown) =>
  api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });

import { useEffect, useState } from "react";
export function useApi<T = any>(path: string, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<(Error & { status?: number }) | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let live = true;
    setLoading(true);
    api<T>(path).then((d) => live && (setData(d), setError(null))).catch((e) => live && setError(e)).finally(() => live && setLoading(false));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  return { data, error, loading };
}

export const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
export const fmt = (v: number | null | undefined, d = 1) => (v == null || Number.isNaN(v) ? "–" : v.toFixed(d));
