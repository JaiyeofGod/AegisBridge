import { useAuthStatus } from "@/features/auth/useAuthSession";
import { fetchDirectoryUsers } from "@/services/directory";
import { useDeferredValue, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/buttons/Button";
import { Panel } from "@/components/cards/Panel";
import { SummaryMetric } from "@/components/cards/SummaryMetric";
import { ErrorState } from "@/components/feedback/ErrorState";
import { LoadingState } from "@/components/feedback/LoadingState";
import { SimulatedDataBanner } from "@/components/feedback/SimulatedDataBanner";
import { AppShell } from "@/components/navigation/AppShell";
import { PageContainer } from "@/components/navigation/PageContainer";
import { PageHeader } from "@/components/navigation/PageHeader";
import { StatusBadge } from "@/components/status/StatusBadge";
import { StaleDataIndicator } from "@/components/status/StaleDataIndicator";
import {
  AssetInventoryTable,
  type AssetTableFilters,
  type FilterOption,
} from "@/features/assets/AssetInventoryTable";
import { mapInventory } from "@/features/assets/mapAsset";
import { useAssetCatalog, useAssetList } from "@/features/assets/useAssetData";
import { localLive, SEEDED_DATA_LABEL, SEEDED_DATA_NOTE } from "@/features/data-origin";
import { formatTimestamp } from "@/lib/format";
import { cn } from "@/lib/cn";
import type { AssetQuery } from "@/services/api-types";
import { apiGet } from "@/services/api-client";
import type { AssetRecord, AssetSectionId } from "@/types/asset";

const sections: { id: AssetSectionId; label: string }[] = [
  { id: "all", label: "All assets" },
  { id: "business-services", label: "Business services" },
  { id: "identities", label: "Identities" },
  { id: "data-quality", label: "Data quality" },
];

const emptyFilters: AssetTableFilters = {
  search: "",
  assetType: "all",
  criticality: "all",
  environment: "all",
  telemetry: "all",
};

const baseEnvironments: FilterOption[] = [
  { value: "production", label: "Production" },
  { value: "lab", label: "Lab" },
  { value: "development", label: "Development" },
];

const baseTelemetry: FilterOption[] = [
  { value: "reporting", label: "Reporting" },
  { value: "missing", label: "Missing" },
  { value: "stale", label: "Stale" },
  { value: "active alerts", label: "Active alerts" },
];

export function AssetInventoryPage() {
  const catalog = useAssetCatalog();
  const [section, setSection] = useState<AssetSectionId>("all");
  const [selectedSlug, setSelectedSlug] = useState("FIN-APP-01");
  const [filters, setFilters] = useState<AssetTableFilters>(emptyFilters);
  const [page, setPage] = useState(1);
  const deferredSearch = useDeferredValue(filters.search.trim());
  const query = useMemo(
    () => toAssetQuery({ ...filters, search: deferredSearch }),
    [filters, deferredSearch],
  );
  const hasServerFilters = Object.values(query).length > 0;
  const needsPageQuery = hasServerFilters || page > 1;
  const filtered = useAssetList({ ...query, page }, needsPageQuery);

  const pageLoading = needsPageQuery && (filtered.isPending || filtered.isPlaceholderData);
  const source = needsPageQuery ? (pageLoading ? undefined : filtered.data) : catalog.data;
  const total =
    source?.total ?? (needsPageQuery ? (filtered.data?.total ?? 0) : (catalog.data?.total ?? 0));
  const totalPages = Math.max(1, Math.ceil(total / (source?.page_size ?? 100)));
  const generatedAt = catalog.dataUpdatedAt
    ? new Date(catalog.dataUpdatedAt).toISOString()
    : new Date().toISOString();
  const snapshot = source
    ? mapInventory(source.items, generatedAt, "Development · Seeded")
    : null;
  const catalogSnapshot = catalog.data
    ? mapInventory(catalog.data.items, generatedAt, "Development · Seeded")
    : null;

  const visible = useMemo(() => {
    const assets = snapshot?.assets ?? [];
    if (section === "business-services") {
      return assets.filter(
        (asset) =>
          asset.category === "application",
      );
    }
    if (section === "identities") {
      return assets.filter((asset) => asset.category === "identity");
    }
    if (section === "data-quality") {
      return assets.filter(
        (asset) => asset.unassignedOwner || !isLiveTelemetry(asset.telemetryStatus),
      );
    }
    return assets;
  }, [snapshot?.assets, section]);

  const selected = visible.find((asset) => asset.slug === selectedSlug) ?? visible[0];
  const typeOptions = uniqueOptions(catalog.data?.items.map((item) => item.asset_type) ?? []);
  const environmentOptions = mergeOptions(
    baseEnvironments,
    catalog.data?.items.map((item) => item.environment) ?? [],
  );
  const telemetryOptions = mergeOptions(
    baseTelemetry,
    catalog.data?.items.map((item) => item.telemetry_status) ?? [],
  );

  return (
    <AppShell environmentLabel="Development · Seeded">
      <PageContainer data-testid="assets-page">
        <PageHeader
          title="Asset inventory"
          description="Know what you protect, who owns it, and where it belongs."
          actions={
            <div className="flex flex-col items-end gap-2.5">
              {localLive ? (
                <AddDeviceGuide />
              ) : (
                <Button
                  type="button"
                  disabled
                  title="Asset creation is not connected in this phase"
                  aria-label="Add asset (not connected in this phase)"
                >
                  Add asset
                </Button>
              )}
              <SimulatedDataBanner message={SEEDED_DATA_NOTE} />
              {catalog.dataUpdatedAt ? (
                <p className="text-xs text-[var(--muted)]" data-testid="last-successful-fetch">
                  Last successful update: {formatTimestamp(generatedAt)}
                </p>
              ) : null}
            </div>
          }
        />

        {localLive && <MonitoringPanel />}
        {localLive && <DiscoveredDevices />}
        {catalog.isPending ? <LoadingState label="Updating" rows={4} /> : null}
        {catalog.isError ? (
          <ErrorState
            title="Asset inventory unavailable"
            description="The asset API did not respond. Retry to load inventory."
            lastSuccessfulAt={catalog.dataUpdatedAt ? generatedAt : undefined}
            onRetry={() => void catalog.refetch()}
          />
        ) : null}
        {needsPageQuery && filtered.isError ? (
          <ErrorState
            title="Asset page unavailable"
            description="The asset page request failed. The unfiltered catalog counts stay visible. Fixture rows are not added."
            onRetry={() => void filtered.refetch()}
          />
        ) : null}
        {catalog.isSuccess && (catalog.isFetching || filtered.isFetching) ? (
          <div className="mb-6">
            <StaleDataIndicator
              message="Refreshing development inventory"
              lastSuccessfulAt={generatedAt}
            />
          </div>
        ) : null}

        {catalog.isSuccess && catalogSnapshot ? (
          <div className="space-y-8">
            <SectionTabs
              section={section}
              onChange={(value) => {
                setSection(value);
                setPage(1);
              }}
            />
            {section === "identities" && <IdentityDirectory />}
            {section === "business-services" && localLive && <BusinessServices />}
            {section === "data-quality" && <p className="text-sm text-[var(--muted)]">Assets missing an owner or current reporting telemetry on the selected inventory page.</p>}
            <section aria-labelledby="asset-summary-heading">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <h2
                  id="asset-summary-heading"
                  className="font-heading text-xl font-bold text-[var(--text)]"
                >
                  Inventory snapshot
                  {catalog.data.total > catalog.data.items.length ? " · first page" : ""}
                </h2>
                <StatusBadge label={SEEDED_DATA_LABEL} tone="warning" />
              </div>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
                {catalogSnapshot.metrics.map((metric) => (
                  <SummaryMetric key={metric.id} metric={metric} />
                ))}
              </div>
              <p className="mt-4 text-xs text-[var(--muted)]">
                {catalog.data.total > catalog.data.items.length
                  ? `Metrics describe the first ${catalog.data.items.length} of ${catalog.data.total} inventory records, not the entire inventory. `
                  : "Counts are inventory facts from the development database. "}
                There is no aggregate security score.
              </p>
            </section>

            <Panel title="Asset inventory" description="Records returned by the asset API.">
              <AssetInventoryTable
                assets={visible}
                total={total}
                emptyMessage={
                  pageLoading
                    ? "Loading inventory page…"
                    : needsPageQuery && filtered.isError
                      ? "Inventory page unavailable."
                      : undefined
                }
                selectedSlug={selectedSlug}
                onSelect={setSelectedSlug}
                filters={filters}
                onFiltersChange={(value) => {
                  setFilters(value);
                  setPage(1);
                }}
                typeOptions={typeOptions}
                environmentOptions={environmentOptions}
                telemetryOptions={telemetryOptions}
              />
              {(totalPages > 1 || page > 1) && (
                <nav
                  aria-label="Asset inventory pagination"
                  className="mt-4 flex flex-wrap items-center gap-3"
                >
                  <Button
                    type="button"
                    disabled={page === 1 || pageLoading}
                    onClick={() => setPage((value) => Math.max(1, value - 1))}
                  >
                    Previous page
                  </Button>
                  <span className="text-sm text-[var(--muted)]" aria-live="polite">
                    Page {page}
                    {pageLoading ? " · loading" : ` of ${totalPages}`}
                  </span>
                  <Button
                    type="button"
                    disabled={page >= totalPages || pageLoading || (needsPageQuery && filtered.isError)}
                    onClick={() => setPage((value) => value + 1)}
                  >
                    Next page
                  </Button>
                </nav>
              )}
              {section !== "all" && totalPages > 1 && (
                <p className="mt-2 text-xs text-[var(--muted)]">
                  This section filters the current page; browse pages to see additional matches.
                </p>
              )}
            </Panel>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2 xl:items-stretch">
              <Panel
                title={selected ? `Selected asset · ${selected.hostname}` : "Selected asset"}
                className="h-full"
              >
                {selected ? (
                  <>
                    <SelectedAsset asset={selected} />
                    {localLive && <HealthHistory assetId={selected.assetId} />}
                  </>
                ) : (
                  <p className="text-sm text-[var(--muted)]">No asset is selected.</p>
                )}
              </Panel>
              <Panel title="Workflow & interpretation" className="h-full">
                <ul className="space-y-3">
                  {catalogSnapshot.interpretationNotes.map((note) => (
                    <li
                      key={note}
                      className="rounded-[var(--radius-control)] bg-[var(--raised)] px-3 py-3 text-sm leading-relaxed text-[var(--muted)]"
                    >
                      {note}
                    </li>
                  ))}
                </ul>
              </Panel>
            </div>
          </div>
        ) : null}
      </PageContainer>
    </AppShell>
  );
}

type PollState = {
  source: string;
  state: string;
  latest_result: string | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_completed_at: string | null;
  received_count: number;
  inserted_count: number;
};

const pollLabels: Record<string, string> = {
  wazuh: "Security alerts",
  agents: "Device monitoring",
  findings: "Vulnerability sync",
};

function MonitoringPanel() {
  const query = useQuery({
    queryKey: ["local-monitoring"],
    queryFn: () => apiGet<PollState[]>("/api/v1/local/monitoring"),
    refetchInterval: 60000,
    retry: false,
  });
  return (
    <Panel title="Monitoring status">
      <div data-testid="monitoring-status" aria-live="polite">
        {query.isError ? (
          <p className="text-sm text-[var(--muted)]">Monitoring status unavailable. <button type="button" className="underline" onClick={() => void query.refetch()}>Retry</button></p>
        ) : query.isPending ? (
          <p className="text-sm text-[var(--muted)]">Checking monitoring sources…</p>
        ) : (
          <div className="grid gap-3 md:grid-cols-3">
            {query.data?.map((poll) => (
              <div key={poll.source} className="rounded border border-[var(--border)] p-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold">{pollLabels[poll.source] ?? poll.source}</span>
                  <StatusBadge label={poll.state} tone={poll.state === "completed" ? "success" : ["failed", "overdue"].includes(poll.state) ? "critical" : poll.state === "disabled" ? "neutral" : "warning"} />
                </div>
                <p className="mt-2 text-[var(--muted)]">Last attempt: {poll.last_attempt_at ? formatTimestamp(poll.last_attempt_at) : "Not yet"}</p>
                <p className="text-[var(--muted)]">Last successful poll: {poll.last_success_at ? formatTimestamp(poll.last_success_at) : "Not yet"}</p>
                {poll.state === "overdue" && <p>Last result: {poll.latest_result ?? "Unknown"}</p>}
                {poll.source === "findings" && poll.state === "partial" && <p>Scan continues on the next poll.</p>}
                {poll.source === "findings" && <p>Last scan completed: {poll.last_completed_at ? formatTimestamp(poll.last_completed_at) : "Not yet"}</p>}
              </div>
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}

function HealthHistory({ assetId }: { assetId: string }) {
  const history = useQuery({
    queryKey: ["local-health", assetId],
    queryFn: () => apiGet<{ observed_at: string; status: string }[]>(`/api/v1/local/assets/${encodeURIComponent(assetId)}/health`),
    refetchInterval: 60000,
    retry: false,
  });
  return (
    <section className="mt-5 border-t border-[var(--border)] pt-4 text-sm" data-testid="health-history">
      <h3 className="font-semibold">Recent reported health changes</h3>
      {history.isError ? <p>Health history unavailable. <button className="underline" type="button" onClick={() => void history.refetch()}>Retry</button></p>
        : history.isPending ? <p>Loading health history…</p>
        : !history.data?.length ? <p className="text-[var(--muted)]">No observations recorded yet.</p>
        : <ul className="mt-2 max-h-64 space-y-2 overflow-auto">
          {history.data.map((row) => <li key={row.observed_at} className="flex flex-wrap justify-between gap-2"><span>{row.status.replaceAll("_", " ")}</span><span className="text-[var(--muted)]">{formatTimestamp(row.observed_at)}</span></li>)}
        </ul>}
      <p className="mt-2 text-xs text-[var(--muted)]">Reported observations only; missing telemetry is not proof of a device outage.</p>
    </section>
  );
}

function CommandCopy({ command, testId, label }: { command: string; testId?: string; label: string }) {
  const [copied, setCopied] = useState("");
  return (
    <div className="space-y-1">
      <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-[var(--raised)] p-2" data-testid={testId}>{command}</pre>
      <button type="button" className="rounded border border-[var(--border)] px-2 py-1" onClick={async () => {
        try { await navigator.clipboard.writeText(command); setCopied("Copied"); }
        catch { setCopied("Select the command and copy manually."); }
      }}>Copy {label}</button>
      <span className="ml-2 text-xs text-[var(--muted)]" role="status">{copied}</span>
    </div>
  );
}

function privateLabIp(value: string) {
  const parts = value.split(".");
  if (parts.length !== 4 || parts.some((part) => !/^(0|[1-9][0-9]{0,2})$/.test(part) || Number(part) > 255)) return false;
  const [a, b] = parts.map(Number);
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

function AddDeviceGuide() {
  const [name, setName] = useState("");
  const [platform, setPlatform] = useState("linux");
  const [remote, setRemote] = useState(false);
  const [manager, setManager] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [prepared, setPrepared] = useState(false);
  const valid = /^[a-z0-9][a-z0-9-]{0,62}$/.test(name);
  const networkValid = !remote || (privateLabIp(manager) && privateLabIp(endpoint) && manager !== endpoint);
  const managerFlag = remote ? " --manager-ip " + manager : "";
  const windowsManagerFlag = remote ? " -ManagerIp " + manager : "";
  const register = "python3 -m deploy.local.wazuh register --name " + name + (remote ? " --agent-ip " + endpoint : "") + " --apply";
  return (
    <details data-testid="add-device-guide" className="w-full max-w-xl rounded-[var(--radius-control)] border border-[var(--border)] p-3 text-sm">
      <summary className="cursor-pointer font-semibold">Add device</summary>
      <div className="mt-3 space-y-3">
        <p>Enroll a new authorized endpoint. Run commands locally; enrollment keys never enter the browser.</p>
        <label className="block">
          Device operating system
          <select
            className="mt-1 block w-full rounded border border-[var(--border)] bg-[var(--raised)] p-2"
            value={platform}
            onChange={(event) => {
              setPlatform(event.target.value);
              setRemote(event.target.value !== "linux");
              setPrepared(false); setAuthorized(false);
            }}
          >
            <option value="linux">Linux</option>
            <option value="macos">macOS</option>
            <option value="windows">Windows</option>
          </select>
        </label>
        <label className="block">
          Connection
          <select className="mt-1 block w-full rounded border border-[var(--border)] bg-[var(--raised)] p-2"
            value={remote ? "remote" : "local"} onChange={(event) => { setRemote(event.target.value === "remote"); setPrepared(false); setAuthorized(false); }}>
            {platform === "linux" ? <option value="local">Same Linux host</option> : null}
            <option value="remote">Separate isolated lab device</option>
          </select>
        </label>
        {remote ? (
          <>
            <p>Enable the isolated lab listener on the managed server using the README first. No default gateway on the lab adapter.</p>
            <label className="block">Manager lab IPv4
              <input className="mt-1 block w-full rounded border border-[var(--border)] bg-[var(--raised)] p-2" value={manager} onChange={(event) => { setManager(event.target.value); setPrepared(false); setAuthorized(false); }} placeholder="192.168.56.10" />
            </label>
            <label className="block">Endpoint lab IPv4
              <input className="mt-1 block w-full rounded border border-[var(--border)] bg-[var(--raised)] p-2" value={endpoint} onChange={(event) => { setEndpoint(event.target.value); setPrepared(false); setAuthorized(false); }} placeholder="192.168.56.11" />
            </label>
            {!networkValid ? <p className="text-xs text-[var(--muted)]">Use two different private IPv4 addresses.</p> : null}
          </>
        ) : null}
        <label className="block">
          Unique device name
          <input
            className="mt-1 block w-full rounded border border-[var(--border)] bg-[var(--raised)] p-2"
            value={name}
            maxLength={63}
            placeholder="lab-endpoint"
            onChange={(event) => { setName(event.target.value); setPrepared(false); setAuthorized(false); }}
          />
        </label>
        <p className="text-xs text-[var(--muted)]">Lowercase letters, digits and hyphens only.</p>
        <label className="flex items-start gap-2">
          <input type="checkbox" checked={authorized} onChange={(event) => { setPrepared(false); setAuthorized(event.target.checked); }} />
          <span>I own or administer this new endpoint and have verified the network is isolated.</span>
        </label>
        <div className="flex gap-2">
          <Button data-testid="prepare-device" type="button" disabled={!valid || !networkValid || !authorized} onClick={() => setPrepared(true)}>Add device</Button>
          <Button type="button" variant="secondary" onClick={() => {
            setPrepared(false); setName(""); setPlatform("linux"); setRemote(false);
            setManager(""); setEndpoint(""); setAuthorized(false);
          }}>Clear</Button>
        </div>
        <p className="text-xs text-[var(--muted)]">Add device prepares enrollment instructions. The endpoint is added to monitoring only after the agent connects.</p>
        {prepared && valid && networkValid && authorized ? (
          <div className="space-y-2">
            <p className="font-semibold">1. Register on the managed server</p>
            <CommandCopy key={register} command={register} testId="device-register-command" label="registration command" />
            <p>Transfer the private key file securely to the endpoint {remote ? "and restrict its file permissions to administrators." : "if needed."} Never paste the key here.</p>
            <p className="font-semibold">2. Install and enroll on the endpoint</p>
            <p>Open an administrator terminal in the local AegisBridge checkout. The command downloads the pinned official package and verifies its checksum before installation. Internet access is required only for the download.</p>
            {platform === "windows" ? (
              <CommandCopy key={windowsManagerFlag} command={'.\\deploy\\local\\windows-agent.ps1 -Download -KeyFile (Read-Host "Private key file path")' + windowsManagerFlag + " -Apply"} testId="device-enroll-command" label="enrollment command" />
            ) : (
              <CommandCopy key={name + managerFlag} command={remote
                ? 'printf "Private key file path: "; IFS= read -r KEY_FILE; sudo python3 -m deploy.local.agent setup --download --key-file "$KEY_FILE"' + managerFlag + " --apply"
                : 'sudo python3 -m deploy.local.agent setup --download --key-file "$HOME/.aegisbridge/enrollment/' + name + '.key" --apply'} testId="device-enroll-command" label="enrollment command" />
            )}
            <p>For an already installed but unenrolled agent, follow the README's enrollment-only command. Existing identities are never overwritten.</p>
            <p className="font-semibold">3. Verify connection on the managed server</p>
            <CommandCopy command="python3 -m deploy.local.wazuh agents" label="verification command" />
            <p>Wait for Active status. Asset inventory updates from received alerts or configured polling.</p>
          </div>
        ) : null}
      </div>
    </details>
  );
}

function SectionTabs({
  section,
  onChange,
}: {
  section: AssetSectionId;
  onChange: (section: AssetSectionId) => void;
}) {
  return (
    <div
      role="tablist"
      aria-label="Asset inventory sections"
      className="mb-8 flex flex-wrap gap-2 border-b border-[var(--border)] pb-3"
    >
      {sections.map((item) => {
        const active = item.id === section;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            className={cn(
              "motion-control inline-flex min-h-11 items-center rounded-[var(--radius-control)] px-3 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]",
              active
                ? "bg-[var(--raised)] text-[var(--accent)]"
                : "text-[var(--muted)] hover:bg-[var(--raised)] hover:text-[var(--text)]",
            )}
            onClick={() => onChange(item.id)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

function SelectedAsset({ asset }: { asset: AssetRecord }) {
  return (
    <dl className="space-y-4 text-sm">
      <div>
        <dt className="text-[var(--muted)]">Business criticality</dt>
        <dd className="mt-1 text-[var(--text)]">{asset.businessContext}</dd>
      </div>
      <div>
        <dt className="text-[var(--muted)]">Network context</dt>
        <dd className="mt-1 text-[var(--text)]">{asset.serviceSegment}</dd>
      </div>
      <div>
        <dt className="text-[var(--muted)]">Security context</dt>
        <dd className="mt-1 text-[var(--text)]">
          {asset.securityContext} · Telemetry {asset.telemetryStatus} · Last seen{" "}
          {asset.lastSeenLabel}
          {asset.telemetryObservedLabel && (
            <> · Last status observed {asset.telemetryObservedLabel} · Last reported {asset.telemetryReportedStatus}</>
          )}
        </dd>
      </div>
      <div>
        <dt className="text-[var(--muted)]">Linked records</dt>
        <dd className="mt-1 text-[var(--text)]">{asset.linkedRecordSummary}</dd>
      </div>
    </dl>
  );
}

function toAssetQuery(filters: AssetTableFilters): AssetQuery {
  return {
    ...(filters.search ? { search: filters.search } : {}),
    ...(filters.assetType !== "all" ? { assetType: filters.assetType } : {}),
    ...(filters.criticality !== "all" ? { criticality: filters.criticality } : {}),
    ...(filters.environment !== "all" ? { environment: filters.environment } : {}),
    ...(filters.telemetry !== "all" ? { telemetryStatus: filters.telemetry } : {}),
  };
}

function isLiveTelemetry(status: string) {
  const normalized = status.toLowerCase();
  return normalized === "active" || normalized === "reporting";
}

function uniqueOptions(values: string[]): FilterOption[] {
  return Array.from(new Set(values.filter(Boolean)))
    .sort((left, right) => left.localeCompare(right))
    .map((value) => ({ value, label: value }));
}

function mergeOptions(base: FilterOption[], extra: string[]): FilterOption[] {
  const seen = new Set(base.map((option) => option.value.toLowerCase()));
  const additions: FilterOption[] = [];
  for (const value of extra) {
    const key = value.toLowerCase();
    if (!value || seen.has(key)) continue;
    seen.add(key);
    additions.push({ value, label: value.replaceAll("_", " ") });
  }
  return [...base, ...additions];
}


function DiscoveredDevices() {
  const discovery = useQuery({
    queryKey: ["assets", "discovered-devices"],
    queryFn: () => apiGet<{items: Array<{ip: string; mac_address: string | null; state: string | null; sensor: string; interface: string; subnet: string; last_observed: string; identity: string}>}>("/api/v1/local/network/devices"),
    refetchInterval: 60000,
    retry: false,
  });
  return <Panel title="Discovered network devices" description="Authorized host neighbor-cache observations, separate from Wazuh-managed inventory. Last observed is not proof of current connectivity.">
    {discovery.isPending && <LoadingState label="Loading discovered devices" />}
    {discovery.isError && <ErrorState title="Discovery inventory unavailable" description="Check the local API." onRetry={() => void discovery.refetch()} />}
    {discovery.data && <div className="overflow-auto">
      {!discovery.data.items.length ? <p className="text-sm text-[var(--muted)]">No authorized network observations imported.</p> :
        <table className="w-full text-left text-sm"><thead><tr>{["IP address", "MAC address", "Host interface", "Cache state", "Last observed"].map(h => <th key={h} className="p-2">{h}</th>)}</tr></thead><tbody>
          {discovery.data.items.map(d => <tr key={JSON.stringify([d.sensor,d.interface,d.subnet,d.ip])} className="border-t border-[var(--border)]">
            <td className="p-2">{d.ip}</td><td className="p-2">{d.mac_address ?? "Not recorded"}</td><td className="p-2">{d.sensor} / {d.interface}</td><td className="p-2">{d.state ?? "Not recorded"}</td><td className="p-2">{formatTimestamp(d.last_observed)}</td>
          </tr>)}
        </tbody></table>}
    </div>}
  </Panel>;
}

function IdentityDirectory() {
  const auth = useAuthStatus();
  const allowed = auth.user?.permissions.includes("directory.read") === true;
  const [page, setPage] = useState(1);
  const directory = useQuery({queryKey: ["asset-identity-directory", page], queryFn: () => fetchDirectoryUsers({page, pageSize: 20}), enabled: allowed, retry: false});
  return <Panel title="Local identities" description="Active workspace accounts available in the authorized operational directory. Not an external identity-provider scan.">
    {!allowed ? <p>Directory permission required.</p> : directory.isPending ? <LoadingState label="Loading identities" /> :
      directory.isError ? <ErrorState title="Directory unavailable" description="Could not read local identities." onRetry={() => void directory.refetch()} /> :
      <><ul className="divide-y divide-[var(--border)]">{directory.data?.items.map(u => <li key={u.id} className="py-2">{u.display_name} · {u.department ?? "No department"} · {u.account_status}</li>)}</ul>
      {!directory.data?.total && <p>No directory identities recorded.</p>}
      <div className="mt-3 flex gap-2"><Button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button><Button disabled={page * 20 >= (directory.data?.total ?? 0)} onClick={() => setPage(page + 1)}>Next</Button></div></>}
  </Panel>;
}

function BusinessServices() {
  const services = useQuery({queryKey: ["local-business-services"], queryFn: () => apiGet<{items: Array<{id: string; name: string; description: string | null}>}>("/api/v1/local/business-services"), retry: false});
  return <Panel title="Recorded business services" description="Local workspace business-process records, not inferred from endpoint names.">
    {services.isPending ? <LoadingState label="Loading business services" /> :
      services.isError ? <ErrorState title="Business services unavailable" description="Could not read local records." onRetry={() => void services.refetch()} /> :
      services.data?.items.length ? <ul className="divide-y divide-[var(--border)]">{services.data.items.map(service => <li key={service.id} className="py-2"><p className="font-medium">{service.name}</p><p className="text-sm text-[var(--muted)]">{service.description ?? "No description recorded"}</p></li>)}</ul> :
      <p>No business services recorded in this workspace.</p>}
  </Panel>;
}
