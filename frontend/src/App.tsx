import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Layout } from "@/components/Layout";
import { Empty, Loading } from "@/components/ui";
import { ApiError } from "@/services/api";

const Overview = lazy(() => import("@/pages/Overview").then((m) => ({ default: m.Overview })));
const Connections = lazy(() => import("@/pages/Connections").then((m) => ({ default: m.Connections })));
const StartScan = lazy(() => import("@/pages/StartScan").then((m) => ({ default: m.StartScan })));
const ScanHistory = lazy(() => import("@/pages/ScanHistory").then((m) => ({ default: m.ScanHistory })));
const ScanDetail = lazy(() => import("@/pages/ScanDetail").then((m) => ({ default: m.ScanDetail })));
const Findings = lazy(() => import("@/pages/Findings").then((m) => ({ default: m.Findings })));
const Nodes = lazy(() => import("@/pages/Nodes").then((m) => ({ default: m.Nodes })));
const InfrastructureMap = lazy(() => import("@/pages/InfrastructureMap").then((m) => ({ default: m.InfrastructureMap })));
const Reports = lazy(() => import("@/pages/Reports").then((m) => ({ default: m.Reports })));
const Compare = lazy(() => import("@/pages/Compare").then((m) => ({ default: m.Compare })));
const Settings = lazy(() => import("@/pages/Settings").then((m) => ({ default: m.Settings })));

const client = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 5000, retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500) },
  },
});

export function App() {
  return (
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <Suspense fallback={<div className="p-8"><Loading /></div>}>
          <Routes>
            <Route element={<Layout />}>
              <Route index element={<Overview />} />
              <Route path="connections" element={<Connections />} />
              <Route path="scan" element={<StartScan />} />
              <Route path="scans" element={<ScanHistory />} />
              <Route path="scans/:id" element={<ScanDetail />} />
              <Route path="findings" element={<Findings />} />
              <Route path="nodes" element={<Nodes />} />
              <Route path="map" element={<InfrastructureMap />} />
              <Route path="reports" element={<Reports />} />
              <Route path="compare" element={<Compare />} />
              <Route path="settings" element={<Settings />} />
              <Route path="*" element={<Empty title="This page does not exist" action={<Link className="underline" to="/">Go to the overview</Link>} />} />
            </Route>
          </Routes>
        </Suspense>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
