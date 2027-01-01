export interface Experiment {
  name: string;
  model: string;
  profile: string;
  objective: string;
  system_prompt: string;
  prompt_mode: string;
  reasoning_history: string;
  memory_policy: string;
  seed: number | null;
  top_k: number | null;
  temperature: number | null;
  top_p: number | null;
  reasoning: string;
  context: number;
  max_tokens: number;
  delay: number;
  turn_limit: number;
}
export interface Entry {
  id: string;
  config: Experiment;
  can_copy_save?: boolean;
  progress?: {
    base?: {
      screen: number;
      date: string;
      money: number;
      squad_visible: number;
    };
    review?: {
      screen: number;
      active: number;
      deaths?: number;
      last_base_date?: string;
    };
    agenda?: {
      screen: number;
      elite_laws?: number;
      law_steps_remaining?: number;
      house_elite?: number;
      senate_elite?: number;
      court_elite?: number;
    };
    ending?: { screen: number; outcome: string };
  };
  mode?: {
    checkpoint_from?: string | null;
    checkpoint_sha256?: string | null;
    manual: boolean;
    documents: boolean;
    inherit_from: string | null;
    inherit_notes: boolean;
    inherit_knowledge?: boolean;
    inherit_software?: boolean;
    inherit_procedures?: boolean;
  };
  updated: number;
  status: string;
  reason: string;
  stats: Record<string, number>;
}
export interface Host {
  profiles: Record<
    string,
    { endpoint: string; model: string; context: number }
  >;
  game: boolean;
  defaults: Experiment;
  campaigns: Entry[];
}
export interface Session extends Entry {
  phase: string;
  triggers?: Record<
    string,
    { command: string; when: string; remaining: number }
  >;
  seq: number;
  context_used: number;
  connected: boolean;
  saves: string[];
  stream: { reasoning: string; content: string; call: string };
}
export interface Frame {
  title: string;
  width: number;
  lines: string[];
  cursor: [number, number] | null;
  runs: [number, number, number, number][];
}
export interface Item {
  kind: string;
  name: string;
  revision: number;
}
export interface EventRow {
  id: number;
  at: number;
  kind: string;
  body: Record<string, any>;
}
export interface Snapshot {
  seq: number;
  screen: EventRow | null;
  assistant: EventRow | null;
  items: Item[];
  events: EventRow[];
}
export type Packet = Partial<Snapshot> & { state: Session };
export type Notify = (message: string) => void;
export const empty: Snapshot = {
  seq: 0,
  screen: null,
  assistant: null,
  items: [],
  events: [],
};
const code = new URLSearchParams(location.hash.slice(1)).get("token");
if (code) {
  sessionStorage.setItem("token", code);
  history.replaceState(null, "", location.pathname);
}
export const headers = () => ({
  Authorization: "Bearer " + (sessionStorage.getItem("token") ?? ""),
});
export async function api<T>(
  path: string,
  data?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch("/api/" + path, {
    method: data !== undefined ? "POST" : "GET",
    signal,
    headers: { ...headers(), "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (res.status === 401) throw new Error("Access code required");
  if (!res.ok) {
    const detail = await res
      .json()
      .then((v) => v.detail)
      .catch(() => res.statusText);
    throw new Error(
      Array.isArray(detail)
        ? detail.map((x) => x.loc.slice(1).join(" ") + " " + x.msg).join(", ")
        : detail || "Request failed",
    );
  }
  return res.json();
}
export async function stream(
  path: string,
  signal: AbortSignal,
  onPacket: (packet: Packet) => void,
) {
  const response = await fetch("/api/" + path + "/live", {
    headers: headers(),
    signal,
  });
  if (!response.ok || !response.body)
    throw new Error("Unable to connect to campaign");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (!signal.aborted) {
    const chunk = await reader.read();
    if (chunk.done) break;
    buffer += chunk.value;
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) if (line) onPacket(JSON.parse(line));
  }
}
export function merge(old: Snapshot, packet: Packet): Snapshot {
  const events = (packet.events || []).filter(
    (e) =>
      ![
        "screen",
        "batch",
        "window",
        "runtime",
        "created",
        "process",
        "document",
        "request",
        "manifest",
        "backend",
        "command",
        "progress",
      ].includes(e.kind),
  );
  const ids = new Set(events.map((e) => e.id));
  let keys = 0,
    activity = 0;
  const recent = [
    ...events,
    ...old.events.filter((e) => !ids.has(e.id)),
  ].filter((e) => (e.kind === "input" ? ++keys <= 7 : ++activity <= 100));
  return {
    seq: packet.state.seq,
    items: packet.items || old.items,
    screen: packet.screen === undefined ? old.screen : packet.screen,
    assistant:
      packet.assistant === undefined ? old.assistant : packet.assistant,
    events: recent,
  };
}
export const stamp = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
export const elapsed = (n: number) =>
  [Math.floor(n / 3600), Math.floor(n / 60) % 60, Math.floor(n) % 60]
    .map((s) => String(s).padStart(2, "0"))
    .join(":");
export const compact = (n: number) =>
  n >= 1000000
    ? (n / 1000000).toFixed(1) + "M"
    : n >= 1000
      ? (n / 1000).toFixed(1) + "k"
      : String(n);
export const pretty = (data: unknown) =>
  typeof data === "string" ? data : JSON.stringify(data, null, 2);
export function parse(raw: string) {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}
export async function download(path: string, id: string) {
  const r = await fetch("/api/" + path + "/export", { headers: headers() });
  if (!r.ok) throw new Error("Export failed");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = id + ".ndjson";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
