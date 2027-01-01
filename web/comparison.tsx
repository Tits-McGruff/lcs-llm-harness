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
      mode.inherit_procedures && "Procedures",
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
  return (
    <Dialog title="Compare campaigns" close={close}>
      <div class="comparison">
        <p class="muted small">
          Snapshot of lifetime totals with current model settings. Open a
          campaign to inspect its objectives and replay. Output per key includes
          tokens spent planning and taking notes.
        </p>
        {campaigns.map((c) => {
          const s = c.stats;
          const metrics = [
            ["Turns", s.turns.toLocaleString()],
            ["Runtime", elapsed(s.runtime)],
            ["Resets", s.resets],
            ["Finished / run", s.procedure_finishes + " / " + s.procedures],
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
              </div>
              <div class="small source">{knowledge(c, campaigns)}</div>
              <div class="small muted">
                Procedures · {s.procedure_writes} writes · {s.procedure_tests}{" "}
                rehearsals · {s.procedure_keys} keys in completed runs
              </div>
              {c.mode?.checkpoint_from && (
                <div class="small muted" title={c.mode.checkpoint_sha256 || ""}>
                  Save from{" "}
                  {campaigns.find(
                    (entry) => entry.id === c.mode?.checkpoint_from,
                  )?.config.name || c.mode.checkpoint_from}{" "}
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
