import { useQuery } from "@tanstack/react-query";

import { localLive, SEEDED_DATA_NOTE } from "@/features/data-origin";
import { apiGet } from "@/services/api-client";

function LocalStatus() {
  const status = useQuery({
    queryKey: ["local", "status"],
    queryFn: () => apiGet<{ monitoring: string; feeds: boolean }>("/api/v1/local/status"),
    refetchInterval: 30000,
    retry: false,
  });
  return (
    <p role="status" className="text-xs text-[var(--muted)]">
      {status.isError
        ? "Connection status unavailable"
        : status.data
          ? `${status.data.monitoring} · CVE updates ${status.data.feeds ? "enabled" : "off"}`
          : "Checking connections…"}
    </p>
  );
}

export function SimulatedDataBanner({
  message = "Simulated demo data — not verified operational results",
}: {
  message?: string;
}) {
  if (localLive && message === SEEDED_DATA_NOTE) return <LocalStatus />;
  return (
    <div
      className="rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--raised)] px-3 py-1.5 text-[11px] font-medium tracking-[0.06em] text-[var(--warning)] uppercase"
      role="note"
      data-testid="simulated-data-banner"
    >
      {message}
    </div>
  );
}
