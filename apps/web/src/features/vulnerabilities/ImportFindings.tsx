import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Button } from "@/components/buttons/Button";
import { useAuthStatus } from "@/features/auth/useAuthSession";
import { apiPostCsrf } from "@/services/api-client";

function scannerXml(xml: string) {
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw new Error("Unsupported XML");
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.querySelector("parsererror")) throw new Error("Invalid XML");
  const rows: Array<{ hostname: string; cve: string }> = [];
  for (const item of Array.from(doc.querySelectorAll("ReportItem, result"))) {
    const hostname =
      item.closest("ReportHost")?.getAttribute("name") ??
      item.querySelector("host")?.firstChild?.textContent?.trim();
    for (const ref of Array.from(item.querySelectorAll('cve, ref[type="cve"]'))) {
      const ids = (ref.getAttribute("id") ?? ref.textContent ?? "").match(/CVE-\d{4}-\d{4,20}/gi);
      if (hostname && ids) for (const cve of ids) rows.push({ hostname, cve });
    }
  }
  return JSON.stringify(rows);
}

export function ImportFindings() {
  const auth = useAuthStatus();
  const cache = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  if (!auth.user?.roles.includes("Administrator")) return null;

  async function submit(file: File) {
    if (file.size > 2000000) return setMessage("Choose a file under 2 MB.");
    setBusy(true);
    setMessage("Reading findings…");
    try {
      const raw = await file.text();
      const content = raw.trimStart().startsWith("<") ? scannerXml(raw) : raw;
      const result = await apiPostCsrf<{ added: number; unique: number }>(
        "/api/v1/local/findings",
        { content },
      );
      setMessage(`Added ${result.added} of ${result.unique} unique device and CVE pairs.`);
      await cache.invalidateQueries();
    } catch {
      setMessage("Import failed. Check access, format and the 1,000 row limit.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button type="button" disabled={busy} onClick={() => input.current?.click()}>
        Import findings
      </Button>
      <input
        hidden
        type="file"
        ref={input}
        accept=".json,.csv,.xml,.nessus"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void submit(file);
        }}
      />
      <span className="max-w-xs text-xs text-[var(--muted)]" role="status">
        {message || "CSV or JSON with hostname and cve, Wazuh JSON, Nessus or OpenVAS XML"}
      </span>
    </>
  );
}
