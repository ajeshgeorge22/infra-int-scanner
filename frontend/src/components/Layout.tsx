import { useQuery } from "@tanstack/react-query";
import {
  Cable, FileText, GitCompareArrows, History, LayoutDashboard, ListChecks, Loader2, Menu, Moon, Network, Play, Server, Settings, Sun, X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { buttonClass, StatusBadge } from "@/components/ui";
import { isActive, timeAgo, words } from "@/lib/format";
import { useTheme } from "@/lib/hooks";
import { api } from "@/services/api";

const GROUPS = [
  ["Monitor", [["/", "Overview", LayoutDashboard], ["/nodes", "Nodes", Server], ["/findings", "Findings", ListChecks], ["/map", "Infrastructure map", Network]]],
  ["Scans", [["/scan", "Start scan", Play], ["/scans", "Scan history", History], ["/reports", "Reports", FileText], ["/compare", "Compare scans", GitCompareArrows]]],
  ["Set up", [["/connections", "Connections", Cable], ["/settings", "Model settings", Settings]]],
] as const;

/** What the scanner is doing right now, on every page. */
function LatestScan() {
  const { data } = useQuery({
    queryKey: ["scans", "latest"], queryFn: () => api.scans({ limit: 1 }),
    refetchInterval: (q) => (q.state.data?.items.some((s) => isActive(s.status)) ? 3000 : 20000),
  });
  const scan = data?.items[0];
  if (!scan) return <span className="text-ink-2">{data ? "No scans yet" : ""}</span>;
  return (
    <Link to={`/scans/${scan.id}`} className="flex min-w-0 items-center gap-2.5 rounded hover:underline">
      {isActive(scan.status) ? <Loader2 aria-hidden className="size-4 shrink-0 animate-spin text-ink-2" /> : <StatusBadge status={scan.status} />}
      <span className="truncate"><span className="hidden text-ink-2 sm:inline">{isActive(scan.status) ? "Scanning " : "Last scan "}</span>{scan.environment_name}<span className="hidden text-ink-2 sm:inline">, {timeAgo(scan.created_at).toLowerCase()}</span></span>
    </Link>
  );
}

export function Layout() {
  const [open, setOpen] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const { pathname } = useLocation();
  const provider = useQuery({ queryKey: ["provider"], queryFn: api.provider });
  useEffect(() => { setOpen(false); window.scrollTo(0, 0); }, [pathname]);
  const model = provider.data?.active;

  return (
    <div className="lg:grid lg:min-h-screen lg:grid-cols-[13.5rem_minmax(0,1fr)] print:block">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded focus:bg-surface focus:px-3 focus:py-2">Skip to content</a>
      <aside className="no-print bg-rail text-rail-ink lg:sticky lg:top-0 lg:h-screen">
        <div className="flex h-full flex-col">
          <div className="flex h-12 items-center justify-between border-b border-rail-line px-4">
            <span className="flex items-center gap-2.5 text-sm font-semibold leading-tight"><img src="/icon.svg" alt="" className="size-6" />Infrastructure Intelligence</span>
            <button type="button" className="rounded p-2 lg:hidden" aria-expanded={open} aria-controls="nav" onClick={() => { setOpen(!open); }}>
              {open ? <X aria-hidden className="size-5" /> : <Menu aria-hidden className="size-5" />}<span className="sr-only">Menu</span>
            </button>
          </div>
          <nav id="nav" aria-label="Main" className={`${open ? "block" : "hidden"} space-y-5 px-2 py-4 lg:block lg:flex-1 lg:overflow-y-auto`}>
            {GROUPS.map(([group, links]) => (
              <div key={group}>
                <p id={`nav-${group}`} className="mb-1 px-2.5 text-xs text-rail-ink-2">{group}</p>
                <ul aria-labelledby={`nav-${group}`} className="space-y-px">
                  {links.map(([to, label, Icon]) => (
                    <li key={to}>
                      <NavLink to={to} end={to === "/" || to === "/scan"} className={({ isActive: here }) => `flex items-center gap-2.5 rounded px-2.5 py-1.5 text-sm outline-offset-[-2px] focus-visible:outline-rail-ink ${here ? "bg-rail-active font-medium" : "text-rail-ink-2 hover:bg-rail-active hover:text-rail-ink"}`}>
                        <Icon aria-hidden className="size-4 shrink-0" />{label}
                      </NavLink>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </nav>
          <Link to="/settings" className={`${open ? "block" : "hidden"} border-t border-rail-line px-4 py-3 text-xs text-rail-ink-2 hover:text-rail-ink lg:block`}>
            Report wording by<span className="block truncate text-sm text-rail-ink">{model ? (model.provider === "mock" ? "Built-in text, no model" : `${words(model.provider)} ${model.resolved_model ?? ""}`) : "…"}</span>
          </Link>
        </div>
      </aside>
      <div className="min-w-0">
        <div className="no-print sticky top-0 z-20 flex h-12 items-center justify-between gap-4 border-b border-line bg-surface px-4 sm:px-6">
          <LatestScan />
          <div className="flex shrink-0 items-center gap-1.5">
            <button type="button" className="rounded p-2 text-ink-2 hover:bg-sunken hover:text-ink" onClick={toggleTheme}>
              {theme === "dark" ? <Sun aria-hidden className="size-4" /> : <Moon aria-hidden className="size-4" />}
              <span className="sr-only">Use {theme === "dark" ? "light" : "dark"} theme</span>
            </button>
            <Link to="/scan" className={buttonClass("primary")}><Play aria-hidden className="size-3.5" />New scan</Link>
          </div>
        </div>
        <main id="main" tabIndex={-1} className="px-4 py-5 outline-none sm:px-6 print:p-0">
          <div className="mx-auto max-w-[90rem]"><Outlet /></div>
        </main>
      </div>
    </div>
  );
}
