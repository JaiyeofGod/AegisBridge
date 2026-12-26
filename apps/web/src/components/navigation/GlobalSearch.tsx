import { Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuthStatus } from "@/features/auth/useAuthSession";
import { fetchAssets } from "@/services/assets";
import { fetchIncidents } from "@/services/incidents";
import { fetchRisks } from "@/services/risks";
import { fetchGovernanceControls } from "@/services/governance";

type Result = { id: string; label: string; to: string; state?: {focusControlId: string} };

export function GlobalSearch() {
  const { user } = useAuthStatus();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Result[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  async function search(event: FormEvent) {
    event.preventDefault();
    const term = query.trim();
    if (!term || busy) return;
    setBusy(true); setResults(null); setFailed(false);
    const tasks: Promise<Result[]>[] = [];
    const has = (p: string) => user?.permissions.includes(p);
    if (has("asset.read")) tasks.push(fetchAssets({search: term, pageSize: 10}).then(r => r.items.map(a => ({id: a.id, label: a.name || a.hostname, to: "/assets/" + encodeURIComponent(a.id)}))));
    if (has("incident.read")) tasks.push(fetchIncidents({search: term, pageSize: 10}).then(r => r.items.map(a => ({id: a.id, label: a.title, to: "/incidents?search=" + encodeURIComponent(a.id)}))));
    if (has("risk.read")) tasks.push(fetchRisks({search: term, pageSize: 10}).then(r => r.items.map(a => ({id: a.id, label: a.title, to: "/risks?search=" + encodeURIComponent(a.id)}))));
    if (has("control.read")) tasks.push(fetchGovernanceControls({q: term, pageSize: 10}).then(r => r.items.map(a => ({id: a.id, label: a.title, to: "/governance", state: {focusControlId: a.id}}))));
    const done = await Promise.allSettled(tasks);
    setResults(done.flatMap(r => r.status === "fulfilled" ? r.value : []));
    setFailed(done.some(r => r.status === "rejected"));
    setBusy(false);
  }
  return <form onSubmit={e => void search(e)} className="relative min-w-0 flex-1 lg:max-w-md">
    <label className="sr-only" htmlFor="global-search">Search local records</label>
    <Search className="pointer-events-none absolute top-3 left-3 size-4 text-[var(--muted)]" aria-hidden />
    <input id="global-search" type="search" value={query} maxLength={200} onChange={e => {setQuery(e.target.value); setResults(null);}}
      placeholder="Search assets, incidents, controls…" disabled={busy || !user}
      className="min-h-11 w-full rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--raised)] py-2 pr-3 pl-10 text-sm text-[var(--text)]" />
    {busy && <p role="status" className="absolute z-40 bg-[var(--surface)] p-2">Searching…</p>}
    {results !== null && <div className="absolute z-40 mt-2 max-h-96 w-full overflow-auto rounded-lg border border-[var(--border)] bg-[var(--surface)] p-3 shadow-lg">
      <button type="button" className="mb-2 text-sm underline" onClick={() => setResults(null)}>Close results</button>
      {failed && <p role="alert">Some record searches failed.</p>}
      {results.length === 0 && <p role="status">No matching accessible records.</p>}
      {results.map(r => <Link key={r.to + r.id} to={r.to} state={r.state} onClick={() => setResults(null)} className="block border-t border-[var(--border)] py-2 text-sm">{r.id} · {r.label}</Link>)}
    </div>}
  </form>;
}
