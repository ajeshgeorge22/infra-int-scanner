import type { Priority, Scan, ScanStatus } from "@/types/api";

export const PRIORITIES: Priority[] = ["critical", "high", "medium", "low", "informational"];

export const isActive = (status: ScanStatus) => status === "queued" || status === "running";

export function words(value: string): string {
  const text = value === "reliability_capacity" ? "reliability and capacity" : value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const trim = (value: number, digits: number) =>
  value.toLocaleString("en", { maximumFractionDigits: digits, minimumFractionDigits: 0 });

export function formatValue(value: number | null | undefined, unit?: string | null): string {
  if (value === null || value === undefined) return "No data";
  if (unit === "ratio") return `${trim(value * 100, 1)}%`;
  if (unit === "s" && value === 0) return "0 s";
  if (unit === "s") return Math.abs(value) < 1 ? `${trim(value * 1000, 0)} ms` : `${trim(value, 2)} s`;
  if (unit === "bytes" || unit === "bytes/s") {
    const suffix = unit === "bytes/s" ? "/s" : "";
    const size = Math.abs(value);
    for (const [name, factor] of [["GiB", 2 ** 30], ["MiB", 2 ** 20], ["KiB", 2 ** 10]] as const) {
      if (size >= factor) return `${trim(value / factor, 1)} ${name}${suffix}`;
    }
    return `${trim(value, 0)} B${suffix}`;
  }
  const size = Math.abs(value);
  const text = trim(value, size >= 100 ? 0 : size >= 10 ? 1 : 2);
  if (!unit) return text;
  return `${text} ${value === 1 && /^[a-z]{2,}s$/i.test(unit) ? unit.slice(0, -1) : unit}`;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "Never";
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "Not started";
  if (seconds < 0.1) return "Under 0.1 s";
  if (seconds < 60) return `${trim(seconds, 1)} s`;
  return `${String(Math.floor(seconds / 60))} min ${String(Math.round(seconds % 60))} s`;
}

export function timeAgo(value: string | null, now = Date.now()): string {
  if (!value) return "Never";
  const seconds = Math.max(0, (now - new Date(value).getTime()) / 1000);
  if (seconds < 60) return "Just now";
  for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]] as const) {
    if (seconds >= size) {
      const count = Math.floor(seconds / size);
      return `${String(count)} ${unit}${count === 1 ? "" : "s"} ago`;
    }
  }
  return "Just now";
}

export const confidenceLabel = (value: number) => (value >= 0.8 ? "High" : value >= 0.5 ? "Medium" : "Low");

export const totalFindings = (scan: Scan) => Object.values(scan.finding_counts).reduce((a, b) => a + b, 0);

export const shortId = (id: string) => id.slice(0, 8);

export const scanLabel = (scan: Scan) => `${formatDate(scan.window_end)}, ${scan.environment_name} (${shortId(scan.id)})`;

/** Only http(s) links from scanned systems may become clickable. */
export function safeHref(url: string): string | undefined {
  try {
    return ["http:", "https:"].includes(new URL(url).protocol) ? url : undefined;
  } catch {
    return undefined;
  }
}
