import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { isActive } from "@/lib/format";
import { api } from "@/services/api";

export const useEnvironments = () => useQuery({ queryKey: ["environments"], queryFn: api.environments });
export const useConnections = () => useQuery({ queryKey: ["connections"], queryFn: api.connections });
export const useBlueprints = () => useQuery({ queryKey: ["blueprints"], queryFn: api.blueprints });
export const useMeta = () => useQuery({ queryKey: ["meta"], queryFn: api.meta, staleTime: Infinity });

/** Scans that have a report, newest first. */
export function useReportScans(environmentId?: string) {
  const result = useQuery({
    queryKey: ["scans", "reports", environmentId],
    queryFn: () => api.scans({ environment_id: environmentId, limit: 100 }),
  });
  return { ...result, scans: result.data?.items.filter((s) => s.has_report) };
}

/** A scan with live progress. Server-sent events trigger refreshes; slow polling covers a dropped stream. */
export function useLiveScan(id: string) {
  const client = useQueryClient();
  const result = useQuery({
    queryKey: ["scan", id],
    queryFn: () => api.scan(id),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 4000 : false),
  });
  const active = result.data ? isActive(result.data.status) : false;
  useEffect(() => {
    if (!active || typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/v1/scans/${id}/events`);
    const refresh = () => void client.invalidateQueries({ queryKey: ["scan", id] });
    source.addEventListener("progress", refresh);
    source.addEventListener("done", () => {
      source.close();
      refresh();
      for (const key of ["scans", "overview", "findings", "nodes", "connections"]) void client.invalidateQueries({ queryKey: [key] });
    });
    return () => { source.close(); };
  }, [active, client, id]);
  return result;
}

/** Filters kept in the URL, so views can be linked and survive a reload. One call can change several of them;
 *  separate calls in the same tick would overwrite each other. */
export function useFilters() {
  const [params, setParams] = useSearchParams();
  const set = useCallback(
    (patch: Record<string, string>) => {
      setParams((current) => {
        const next = new URLSearchParams(current);
        for (const [name, value] of Object.entries(patch)) {
          if (value) next.set(name, value);
          else next.delete(name);
        }
        return next;
      }, { replace: true });
    },
    [setParams],
  );
  return { get: (name: string) => params.get(name) ?? "", set };
}

type Theme = "light" | "dark";
export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  return [theme, () => {
    const next = theme === "dark" ? "light" : "dark";
    localStorage.setItem("theme", next);
    setTheme(next);
  }];
}
