import * as Dialog from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { Button } from "@/components/buttons/Button";
import { Panel } from "@/components/cards/Panel";
import { AppShell } from "@/components/navigation/AppShell";
import { PageContainer } from "@/components/navigation/PageContainer";
import { PageHeader } from "@/components/navigation/PageHeader";
import { useAuthStatus } from "@/features/auth/useAuthSession";
import { localLive } from "@/features/data-origin";
import { apiGet, apiMutate } from "@/services/api-client";

type Field = { name: string; label: string; kind?: "text" | "long" | "select" | "number" | "date" | "file" | "check"; options?: string[]; optional?: boolean; path?: boolean; max?: number };
type Action = { label: string; route: string; method: "GET" | "POST" | "PUT"; permissions: string[]; admin?: boolean; fields?: Field[]; note?: string; eventExport?: boolean };
const local = "/api/v1/local";
const wf = local + "/workflows";
const id = (name: string, label: string): Field => ({ name, label, path: true, max: 32 });
const field = (name: string, label: string, max = 200): Field => ({ name, label, max });
const long = (name: string, label: string, max = 2000): Field => ({ name, label, kind: "long", max });
const choice = (name: string, label: string, options: string[]): Field => ({ name, label, kind: "select", options });
const approval = (label: string): Field => ({ name: "authorized", label, kind: "check" });
const file = (max: number): Field => ({ name: "content", label: "Local UTF-8 file", kind: "file", max });
const hash = field("sha256", "Independently trusted SHA-256", 64);
const rationale = long("rationale", "Rationale");
const roles = ["Administrator", "CISO", "GRC Analyst", "SOC Analyst", "Security Engineer", "Auditor", "Read Only"];
const groups: { name: string; actions: Action[] }[] = [
  { name: "Network monitoring", actions: [
    { label: "View 24-hour network summary", route: local + "/network/summary", method: "GET", permissions: ["asset.read"], note: "Counts selected DHCP, flow, alert and DNS response metadata; not a complete LAN scan." },
    { label: "View passive observations", route: local + "/network/observations", method: "GET", permissions: ["asset.read"], note: "Discovered devices are not enrolled endpoints; observations are retained for 30 days." },
    { label: "Import authorized sensor metadata", route: local + "/network/import", method: "POST", permissions: ["asset.read"], admin: true, fields: [choice("source", "Source", ["neighbors", "suricata", "dhcp"]), field("sensor", "Sensor name", 64), field("interface", "Interface", 64), field("subnet", "Approved private subnet (CIDR)", 43), file(2_000_000), approval("I own or have explicit permission to monitor this subnet.")], note: "Import existing passive records only; no network scanning or packet capture is initiated." },
  ] },
  { name: "Offline intelligence", actions: [
    { label: "Add indicator", route: wf + "/indicators", method: "POST", permissions: ["threat_intel.read"], admin: true, fields: [choice("indicator_subtype", "Indicator type", ["ipv4", "ipv6", "domain", "url", "md5", "sha1", "sha256"]), field("value", "Indicator value", 2048), long("summary", "Observation notes")], note: "Manual local observation, not a confirmed compromise. No network lookups." },
    { label: "View snapshot freshness", route: local + "/intelligence/snapshots", method: "GET", permissions: ["vulnerability.read"] },
    { label: "View OSV references", route: local + "/intelligence/osv", method: "GET", permissions: ["vulnerability.read"] },
    { label: "Import verified snapshot", route: local + "/intelligence/import", method: "POST", permissions: ["vulnerability.manage"], admin: true, fields: [choice("source", "Source", ["nvd", "kev", "epss", "osv"]), {name: "source_date", label: "Source date", kind: "date"}, hash, file(2_000_000)] },
    { label: "Record SSVC decision", route: local + "/vulnerabilities/:vulnerability_id/ssvc", method: "POST", permissions: ["vulnerability.manage"], admin: true, fields: [id("vulnerability_id", "Vulnerability record ID"), field("asset_id", "Asset record ID", 32), choice("decision", "Decision", ["pending_review", "track", "track_star", "attend", "act"]), rationale], note: "Records an analyst decision; does not execute remediation." },
  ] },
  { name: "Detection and SOC", actions: [
    { label: "Export selected Sigma events", route: local + "/detections/events/export", method: "POST", permissions: ["alert.read", "asset.read", "detection.read"], fields: [choice("source", "Source", ["wazuh", "suricata"]), approval("I authorize this local metadata export.")], eventExport: true, note: "Latest 1,000 selected references from 24 hours, not raw logs. Save exact event bytes for the offline matcher." },
    { label: "Import verified Sigma review", route: wf + "/sigma/reviews", method: "POST", permissions: ["detection.manage"], fields: [hash, file(100_000), approval("I authorize this local Sigma report.")], note: "Import digest-bound pySigma evaluation counts, not raw endpoint logs or a deployment claim." },
    { label: "View Sigma reviews", route: wf + "/sigma/reviews", method: "GET", permissions: ["detection.read"] },
    { label: "View rule catalog", route: local + "/detections", method: "GET", permissions: ["detection.read"] },
    { label: "Validate synthetic fixtures", route: local + "/detections/validate", method: "POST", permissions: ["detection.manage"], admin: true, note: "Validates metadata rules only; does not deploy rules or generate real endpoint activity." },
    { label: "Review latest Wazuh references", route: local + "/detections/review", method: "GET", permissions: ["alert.read", "detection.read"] },
    { label: "Record alert triage", route: local + "/alerts/:alert_id/triage", method: "POST", permissions: ["alert.read"], admin: true, fields: [id("alert_id", "Alert record ID"), choice("status", "Status", ["new", "in_review", "resolved", "dismissed"]), choice("severity", "Severity", ["not_assigned", "low", "medium", "high", "critical"]), rationale] },
  ] },
  { name: "Incident response", actions: [
    { label: "Create investigation", route: wf + "/incidents", method: "POST", permissions: ["incident.manage"], fields: [field("title", "Title"), long("summary", "Summary", 8000), choice("severity", "Severity", ["informational", "low", "medium", "high", "critical"]), choice("playbook", "Manual playbook", ["authentication", "endpoint", "network"]), ...["alert", "risk", "vulnerability"].map((name) => ({...field(name + "_id", name + " record ID", 32), optional: true}))] },
    { label: "Add timeline note", route: wf + "/incidents/:item/notes", method: "POST", permissions: ["incident.manage"], fields: [id("item", "Incident ID"), long("note", "Note", 4000)] },
    { label: "Link verified evidence", route: wf + "/incidents/:item/evidence", method: "POST", permissions: ["incident.manage", "evidence.read", "evidence.download"], fields: [id("item", "Incident ID"), field("evidence_id", "Evidence ID", 32), long("note", "Link rationale", 1000)] },
    { label: "Verify and export case manifest", route: wf + "/incidents/:item/manifest", method: "GET", permissions: ["incident.read", "alert.read", "risk.read", "vulnerability.read", "evidence.read", "evidence.download"], fields: [id("item", "Incident ID")] },
  ] },
  { name: "Governance and risk", actions: [
    { label: "Record control assessment", route: "/api/v1/governance/controls/:item/tests", method: "POST", permissions: ["control.manage"], fields: [id("item", "Control ID"), choice("result", "Assessment result", ["pass", "fail", "partial", "inconclusive"]), long("notes", "Assessment notes", 8000)], note: "Records a manual control test, not automated assessment." },
    { label: "Create risk", route: wf + "/risks", method: "POST", permissions: ["risk.manage"], fields: [field("title", "Title"), long("statement", "Risk statement", 8000), {name:"likelihood",label:"Likelihood (1–5)",kind:"number",max:5}, {name:"impact",label:"Impact (1–5)",kind:"number",max:5}] },
    { label: "Import licensed framework references", route: wf + "/controls/import", method: "POST", permissions: ["control.manage"], fields: [choice("framework", "Framework", ["NIST-CSF", "CIS", "NIST-800-53", "NIST-800-171", "ISO-27001", "PCI-DSS"]), hash, file(500_000), approval("I have permission to use these references.")], note: "Existing controls will not be overwritten." },
    { label: "Create control reference", route: wf + "/controls", method: "POST", permissions: ["control.manage"], fields: [choice("framework", "Framework", ["NIST-CSF", "CIS", "NIST-800-53", "NIST-800-171", "ISO-27001", "PCI-DSS"]), field("code", "Control code", 32), field("title", "Operator-defined title")], note: "Operator-defined reference, not official framework equivalence or certification." },
    { label: "Map control references", route: wf + "/controls/:item/mapping", method: "POST", permissions: ["control.manage"], fields: [id("item", "Source control ID"), field("target_id", "Target control ID", 32)] },
    { label: "Set target status", route: wf + "/controls/:item/target", method: "PUT", permissions: ["control.manage"], fields: [id("item", "Control ID"), choice("status", "Target", ["implemented", "partially_implemented", "not_implemented", "not_applicable"]), rationale] },
    { label: "Link test evidence", route: wf + "/controls/:item/trace", method: "POST", permissions: ["control.manage", "evidence.read", "evidence.download"], fields: [id("item", "Control ID"), field("test_id", "Test ID", 32), field("evidence_id", "Evidence ID", 32)] },
    { label: "View and export control profile", route: wf + "/controls/profile", method: "GET", permissions: ["control.read"] },
    { label: "View risk trace", route: wf + "/risks/:item/trace", method: "GET", permissions: ["risk.read", "control.read", "evidence.read"], fields: [id("item", "Risk ID")] },
  ] },
  { name: "Vendor risk", actions: [
    { label: "View vendors", route: wf + "/vendors", method: "GET", permissions: ["risk.read"] },
    { label: "Create vendor", route: wf + "/vendors", method: "POST", permissions: ["risk.manage"], fields: [field("name", "Vendor name"), field("service", "Service name"), long("description", "Service description")] },
    { label: "Assess vendor", route: wf + "/vendors/:item/assessments", method: "POST", permissions: ["risk.manage"], fields: [id("item", "Vendor ID"), choice("outcome", "Outcome", ["pending_review", "conditional", "rejected", "approved"]), long("notes", "Assessment rationale", 4000), choice("severity", "Finding severity", ["informational", "low", "medium", "high", "critical"]), long("finding", "Finding")], note: "Approval requires risk acceptance permission. Findings remain historical." },
    { label: "View vendor assessment history", route: wf + "/vendors/:item", method: "GET", permissions: ["risk.read"], fields: [id("item", "Vendor ID")] },
  ] },
  { name: "Access governance", actions: [
    { label: "View access requests", route: wf + "/access/requests", method: "GET", permissions: [] },
    { label: "Request role", route: wf + "/access/requests", method: "POST", permissions: [], fields: [choice("role_name", "Role", roles), rationale], note: "Requesting a role does not grant it." },
    { label: "Decide request", route: wf + "/access/requests/:item/decision", method: "POST", permissions: ["user.role.manage"], fields: [id("item", "Request ID"), choice("decision", "Decision", ["approve", "deny"]), long("note", "Review note")] },
    { label: "Grant approved role", route: wf + "/access/requests/:item/grant", method: "POST", permissions: ["administration.manage", "user.role.manage"], fields: [id("item", "Approved request ID"), long("note", "Grant justification")], note: "Adds only the approved role to the requester's account and revokes its sessions. Requires a separate administrator action." },
    { label: "Start access review", route: wf + "/access/reviews", method: "POST", permissions: ["user.role.manage"], fields: [field("name", "Review name")] },
    { label: "Review account", route: wf + "/access/reviews/:item/:subject_id", method: "POST", permissions: ["user.role.manage"], fields: [id("item", "Review ID"), id("subject_id", "User ID"), choice("decision", "Decision", ["retain", "remediate"]), long("note", "Review note")] },
    { label: "View and export access review", route: wf + "/access/reviews/:item/report", method: "GET", permissions: ["administration.read", "audit.read"], fields: [id("item", "Review ID")] },
  ] },
  { name: "Local research", actions: [
    { label: "Evaluate verified numeric CSV", route: wf + "/research/evaluate", method: "POST", permissions: ["dataset.manage"], fields: [field("name", "Dataset name"), field("source", "Source"), field("revision", "Pinned revision", 64), field("license", "License",120), hash, file(1_000_000), approval("I have the right to use this dataset locally.")], note: "CSV must contain explicit train/test splits, labels and numeric features. Raw rows are not retained by this API." },
  ] },
];

const inputClass = "min-h-10 w-full rounded-md border border-[var(--border)] bg-[var(--canvas)] px-3 py-2 text-[var(--text)]";
function Operation({action}: {action: Action}) {
  const uid = useId();
  const queryClient = useQueryClient();
  const [busy,setBusy] = useState(false);
  const [result,setResult] = useState<unknown>(undefined);
  const [error,setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true); setError(""); setResult(undefined);
    try {
      let route = action.route;
      const body: Record<string, unknown> = {};
      for (const f of action.fields ?? []) {
        const raw = data.get(f.name);
        if (f.kind === "file") {
          if (!(raw instanceof File) || !raw.size || raw.size > (f.max ?? 0)) throw new Error("Choose a nonempty file within the size limit.");
          body[f.name] = new TextDecoder("utf-8", {fatal:true, ignoreBOM:true}).decode(await raw.arrayBuffer());
        } else if (f.kind === "check") {
          if (raw !== "on") throw new Error("Explicit authorization is required.");
          body[f.name] = true;
        } else {
          const value = String(raw ?? "").trim();
          if (!value && f.optional) continue;
          if (!value || (f.max && f.kind !== "number" && value.length > f.max)) throw new Error(`Check ${f.label}.`);
          if (f.path) {
            if (!/^[A-Za-z0-9_-]{1,32}$/.test(value)) throw new Error("Use a valid record ID.");
            route = route.replace(":" + f.name, encodeURIComponent(value));
          } else if (f.kind === "number") body[f.name] = Number(value);
          else body[f.name] = value;
        }
      }
      setResult(action.method === "GET" ? await apiGet<unknown>(route) : await apiMutate<unknown>(action.method, route, body));
      if (action.method !== "GET") await queryClient.invalidateQueries();
    } catch (e) { setError(e instanceof Error ? e.message : "Operation failed."); }
    finally { setBusy(false); }
  }
  function download() {
    const content = action.eventExport && result && typeof result === "object" && "content" in result && typeof result.content === "string" ? result.content : undefined;
    const url = URL.createObjectURL(new Blob([content ?? JSON.stringify(result, null, 2)], {type:"application/json"}));
    const a = document.createElement("a"); a.href = url; a.download = content === undefined ? "aegisbridge-local-result.json" : "aegisbridge-sigma-events.json"; a.click(); URL.revokeObjectURL(url);
  }
  return <Panel title={action.label} description={action.note}>
    <form className="space-y-3" onSubmit={(e) => void submit(e)} aria-label={action.label}>
      {(action.fields ?? []).map((f) => <div key={f.name}>
        <label htmlFor={uid + f.name} className="mb-1 block text-sm font-medium">{f.label}{f.optional ? " (optional)" : ""}</label>
        {f.kind === "select" ? <select id={uid+f.name} name={f.name} className={inputClass} required>{f.options?.map(v => <option key={v}>{v}</option>)}</select> :
          f.kind === "long" ? <textarea id={uid+f.name} name={f.name} className={inputClass} rows={3} maxLength={f.max} required={!f.optional}/> :
          f.kind === "check" ? <input id={uid+f.name} name={f.name} type="checkbox" required/> :
          <input id={uid+f.name} name={f.name} className={inputClass} type={f.kind === "file" ? "file" : f.kind === "date" ? "date" : f.kind === "number" ? "number" : "text"} maxLength={f.kind === "text" || !f.kind ? f.max : undefined} min={f.kind === "number" ? 1 : undefined} max={f.kind === "number" ? f.max : undefined} required={!f.optional}/>}</div>)}
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>{busy ? "Working…" : action.method === "GET" ? "Load" : "Submit"}</Button>
        <Button type="reset" variant="secondary" disabled={busy} onClick={() => { setError(""); setResult(undefined); }}>Clear</Button>
      </div>
    </form>
    {error && <p role="alert" className="mt-3 text-sm text-[var(--critical)]">{error}</p>}
    {result !== undefined && <div className="mt-4 space-y-2"><p role="status">Operation completed.</p><pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded border border-[var(--border)] p-3 text-xs">{JSON.stringify(result,null,2)}</pre><Button type="button" variant="secondary" onClick={download}>Save result locally</Button></div>}
  </Panel>;
}

export function LocalOperationsPage() {
  const auth = useAuthStatus();
  const [selected,setSelected] = useState(groups[0].name);
  const permitted = (action: Action) => action.permissions.every(p=>auth.user?.permissions.includes(p)) && (!action.admin || auth.user?.roles.includes("Administrator"));
  const visible = groups.filter(g=>g.actions.some(permitted));
  const current = visible.find(g=>g.name===selected) ?? visible[0];
  return <AppShell><PageContainer data-testid="local-operations-page"><PageHeader title="Local security workflows" description="Operate authorized local records and export evidence without an external service."/>
    {!localLive || auth.user?.data_origin !== "operator" ? <Panel title="Local Live only">These workflows are not available in Demo.</Panel> : <>
      <nav aria-label="Workflow categories" className="mb-6 flex flex-wrap gap-2">{visible.map(g=><Button key={g.name} type="button" variant={current?.name===g.name ? "primary" : "secondary"} aria-pressed={current?.name===g.name} onClick={()=>setSelected(g.name)}>{g.name}</Button>)}</nav>
      <div className="grid gap-4 xl:grid-cols-2">{current?.actions.filter(permitted).map(a=><Operation key={a.label} action={a}/>)}</div>
    </>}
  </PageContainer></AppShell>;
}


/** Use the same permission-checked workflow from its owning module. */
export function LocalWorkflowAction({ label, workflow }: { label: string; workflow: string }) {
  const auth = useAuthStatus();
  const action = groups.flatMap(g => g.actions).find(a => a.label === workflow);
  const allowed = localLive && auth.user?.data_origin === "operator" && action &&
    action.permissions.every(p => auth.user?.permissions.includes(p)) &&
    (!action.admin || auth.user?.roles.includes("Administrator"));
  if (!allowed || !action) return <Button disabled title="Requires a permitted Local Live account">{label}</Button>;
  return <Dialog.Root>
    <Dialog.Trigger asChild><Button>{label}</Button></Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-black/60" />
      <Dialog.Content className="fixed inset-x-4 top-[8vh] z-50 mx-auto max-h-[84vh] max-w-xl overflow-auto rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4 text-[var(--text)]">
        <Dialog.Title className="mb-2 text-lg font-semibold">{label}</Dialog.Title>
        <Dialog.Description className="mb-3 text-sm text-[var(--muted)]">Save a record in this local workspace.</Dialog.Description>
        <Operation action={action} />
        <Dialog.Close asChild><Button variant="secondary" className="mt-4">Close</Button></Dialog.Close>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
