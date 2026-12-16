export const localLive = import.meta.env.VITE_LOCAL_LIVE === "true";
export const SEEDED_DATA_LABEL = localLive ? "LOCAL WORKSPACE" : "DEVELOPMENT / SEEDED";
export const SEEDED_DATA_NOTE = localLive
  ? "Local workspace"
  : "Development seeded data — not live production. Wazuh and external feeds are not connected.";
