import { Bell } from "lucide-react";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchOverview } from "@/services/overview";

export function NotificationButton() {
  const [open, setOpen] = useState(false);
  const overview = useQuery({queryKey: ["overview"], queryFn: fetchOverview, enabled: open, retry: false, staleTime: 30_000});
  return <div className="relative">
    <button type="button" className="motion-control inline-flex min-h-11 min-w-11 items-center justify-center rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--raised)] text-[var(--text)]"
      aria-label="Notifications" aria-expanded={open} onClick={() => setOpen(!open)}>
      <Bell className="size-4" aria-hidden />
    </button>
    {open && <section aria-label="Security notifications" className="absolute right-0 z-40 mt-2 w-[min(20rem,85vw)] rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4 shadow-lg">
      <h2 className="font-semibold">Security highlights</h2>
      <p className="mb-3 text-xs text-[var(--muted)]">Current local overview; not a separate unread-notification history.</p>
      {overview.isPending && <p role="status">Loading…</p>}
      {overview.isError && <p role="alert">Highlights unavailable.</p>}
      {overview.data?.security_highlights.length === 0 && <p>No current highlights.</p>}
      {overview.data?.security_highlights.map(item => <div key={item.id} className="border-t border-[var(--border)] py-2"><p className="font-medium">{item.title}</p><p className="text-sm text-[var(--muted)]">{item.detail}</p></div>)}
    </section>}
  </div>;
}
