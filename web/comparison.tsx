import { useState } from "preact/hooks";
import { Dialog } from "./editor";
import { compact, elapsed } from "./data";
import type { Entry } from "./data";

function knowledge(campaign: Entry, campaigns: Entry[]) {
  const mode = campaign.mode;
  if (!mode) return "Unspecified";
  const sources = [];
  if (mode.manual) sources.push("Manual");
  if (mode.documents) sources.push("Reference text");
  if (mode.inherit_from) {
    const parent = campaigns.find((c) => c.id === mode.inherit_from);
    const parts = [
      mode.inherit_notes && "Notes",
      mode.inherit_knowledge && "Knowledge",
      mode.inherit_software && "Software",
      mode.inherit_procedures && "Legacy procedures",
    ].filter(Boolean);
    sources.push(
      parts.join(" + ") + " from " + (parent?.config.name ?? mode.inherit_from),
    );
  }
  return sources.join(" · ") || "Blind";
}

interface Props {
  campaigns: Entry[];
  close: () => void;
  select: (id: string) => void;
}

export function Comparison({ campaigns, close, select }: Props) {
  const [query, search] = useState("");
  const [checkpoint, filter] = useState("");
  const [order, sort] = useState("recent");
  const saves = new Map<string, string>();
  const names = new Map(campaigns.map((c) => [c.id, c.config.name]));
  for (const { mode } of campaigns) {
    if (mode?.checkpoint_sha256 && mode.checkpoint_from) {
      saves.set(
        mode.checkpoint_sha256,
        names.get(mode.checkpoint_from) ?? mode.checkpoint_from,
      );
    }
  }
  const rate = (s: Entry["stats"]) =>
    s.generation_seconds ? s.completion / s.generation_seconds : 0;
  const rank = (c: Entry) => {
    const s = c.stats;
    if (order === "agenda")
      return -(c.progress?.agenda?.law_steps_remaining ?? Infinity);
    if (order === "active") return c.progress?.review?.active ?? -Infinity;
    if (order === "speed") return rate(s);
    if (order === "commands") return s.commands;
    if (order === "batch") return s.batches ? s.keys / s.batches : 0;
    if (order === "cost") return s.keys ? -s.completion / s.keys : -Infinity;
    return c.updated;
  };
  const terms = query.toLowerCase().trim().split(/\s+/);
  const shown = campaigns
    .filter((c) => {
      if (checkpoint && (c.mode?.checkpoint_sha256 ?? "new") !== checkpoint)
        return false;
      const text = [
        c.config.name,
        c.config.model,
        c.config.profile,
        c.id,
        knowledge(c, campaigns),
      ]
        .join(" ")
        .toLowerCase();
      return terms.every((word) => text.includes(word));
    })
    .sort((a, b) => rank(b) - rank(a) || b.updated - a.updated);
  return (
    <Dialog title="Compare campaigns" close={close}>
      <div class="comparison">
        <p class="muted small">
          Snapshot of lifetime totals with current model settings. Open a
          campaign to inspect its objectives and replay. Output per key includes
          tokens spent planning and taking notes.
        </p>
        <div class="compare-filters">
          <input
            type="search"
            aria-label="Filter campaigns"
            placeholder="Campaign, model or knowledge"
            value={query}
            onInput={(event) => search(event.currentTarget.value)}
          />
          <select
            aria-label="Starting checkpoint"
            value={checkpoint}
            onChange={(event) => filter(event.currentTarget.value)}
          >
            <option value="">All starting games</option>
            <option value="new">New games</option>
            {[...saves].map(([hash, name]) => (
              <option key={hash} value={hash}>
                {hash.slice(0, 8)} · {name}
              </option>
            ))}
          </select>
          <select
            aria-label="Compare by"
            value={order}
            onChange={(event) => sort(event.currentTarget.value)}
          >
            <option value="recent">Last updated</option>
            <option value="agenda">Closest laws to Elite</option>
            <option value="active">Most active members observed</option>
            <option value="speed">Fastest generation</option>
            <option value="commands">Most shell runs</option>
            <option value="batch">Most keys per batch</option>
            <option value="cost">Fewest output tokens per key</option>
          </select>
        </div>
        <p class="small muted" role="status">
          Showing {shown.length} of {campaigns.length} campaigns
        </p>
        {shown.map((c) => {
          const s = c.stats;
          const metrics = [
            ["Last base", c.progress?.base?.date ?? "—"],
            ["Funds", c.progress?.base?.money?.toLocaleString() ?? "—"],
            ["Last active count", c.progress?.review?.active ?? "—"],
            ["Elite laws", c.progress?.agenda?.elite_laws ?? "—"],
            ["Turns", s.turns.toLocaleString()],
            ["Runtime", elapsed(s.runtime)],
            ["Resets", s.resets],
            ["Shell errors / runs", s.command_errors + " / " + s.commands],
            ["Agent keys", s.keys.toLocaleString()],
            ["Keys / batch", s.batches ? (s.keys / s.batches).toFixed(2) : "—"],
            ["Output tokens", (s.estimated ? "≈" : "") + compact(s.completion)],
            ["Output / key", s.keys ? (s.completion / s.keys).toFixed(1) : "—"],
          ];
          return (
            <section key={c.id}>
              <button onClick={() => select(c.id)} title={c.config.objective}>
                <span class={"dot " + c.status} />
                <b class="cut">{c.config.name}</b>
                <span class="grow" />
                <span class="dim small">{c.id.slice(0, 6)}</span>
              </button>
              <div class="small muted">
                {c.config.model} · {c.config.context.toLocaleString()} context ·{" "}
                {c.config.reasoning} reasoning
                {s.generation_seconds > 0 &&
                  " · " +
                    (s.estimated ? "≈" : "") +
                    rate(s).toFixed(1) +
                    " tokens/s"}
              </div>
              <div class="small source">{knowledge(c, campaigns)}</div>
              <div class="small muted">
                Workspace · {s.file_writes} file revisions · {s.command_keys}{" "}
                keys via Python
                {s.peak_bytes > 0 &&
                  " · " + (s.peak_bytes / 1048576).toFixed(1) + " MiB peak"}
              </div>
              {c.mode?.checkpoint_from && (
                <div class="small muted" title={c.mode.checkpoint_sha256 || ""}>
                  Save from{" "}
                  {names.get(c.mode.checkpoint_from) || c.mode.checkpoint_from}{" "}
                  · {c.mode.checkpoint_sha256?.slice(0, 8)}
                </div>
              )}
              <dl>
                {metrics.map(([label, value]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
            </section>
          );
        })}
      </div>
    </Dialog>
  );
}
