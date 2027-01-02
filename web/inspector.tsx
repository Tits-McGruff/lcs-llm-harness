import { useState, useEffect, useRef } from "preact/hooks";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Brain,
  Braces,
  ChevronDown,
  Clock3,
  Code2,
  Database,
  Download,
  FileText,
  History,
  MessageSquare,
  Notebook,
  Search,
  SendHorizontal,
  SquareTerminal,
  TriangleAlert,
  Wrench,
} from "lucide-preact";
import type { EventRow, Item, Session, Snapshot, Notify } from "./data";
import { api, download, parse, pretty, stamp } from "./data";

interface Props {
  path: string;
  data: Snapshot;
  session: Session;
  replay: boolean;
  seek: (n: number | null) => void;
  notify: Notify;
  message: (text: string) => Promise<void>;
}
const labels: Record<string, string> = {
  created: "Campaign created",
  request: "Inference request",
  handoff: "Handoff",
  manual_boundary: "Manual control",
  manifest: "Run configuration",
  progress: "Game progress",
  file: "Workspace file",
  workspace: "Workspace initialized",
  command: "Shell command",
  execution: "Command result",
  trigger: "Trigger",
  trial: "Study started",
  trial_end: "Study stopped",
  backend: "Inference worker",
  script: "Archived script",
  record: "Program record",
  hook: "Program trigger",
  window: "Context initialized",
  status: "Campaign",
  process: "Game process",
  error: "Error",
  input: "Key",
  screen: "Screen",
  agent: "Agent",
  assistant: "Model",
  tool: "Tool call",
  result: "Tool result",
  interruption: "Interrupted",
  procedure: "Archived procedure",
  note: "Memory",
  document: "Document",
  message: "Operator",
  config: "Settings",
  batch: "Keyboard batch",
  compaction: "Context reset",
  loop: "Loop recovery",
  retry: "Retry",
  exit: "Game closed",
  restore: "Loaded save",
  checkpoint: "Checkpoint",
  runtime: "Runtime",
  partial: "Partial generation",
};
const describe = (e: EventRow) => {
  const b = e.body;
  switch (e.kind) {
    case "screen":
      return b.screen.lines
        .filter((s: string) => s.trim())
        .join(" ")
        .slice(0, 180);
    case "assistant":
      return (
        b.content ||
        b.reasoning ||
        b.calls.map((c: any) => c.name + " " + c.arguments).join(" ") ||
        b.finish
      ).slice(0, 240);
    case "tool":
      return b.name + " " + b.arguments;
    case "result":
      if (b.output?.mismatch)
        return b.name + " · " + b.output.sent + " sent · " + b.output.mismatch;
      return b.name + " · " + pretty(b.output);
    case "admission":
      return b.reason;
    case "status":
      return b.status + " " + b.reason;
    case "execution":
      return (
        (b.line || "") +
        " · " +
        (b.output || b.interrupted || "Exit " + b.exit_code)
      );
    case "file":
      return (
        b.name +
        " · " +
        (b.value === null ? "Deleted" : (b.value.size ?? 0) + " bytes")
      );
    case "note":
    case "document":
    case "procedure":
      return b.name + " · " + (b.value === null ? "Deleted" : pretty(b.value));
    case "message":
      return b.text;
    case "input":
      return b.origin + " · " + b.key;
    case "exit":
      if (b.code == null) return "Process ended · no exit code available";
      return b.code
        ? "Exit code 0x" + (b.code >>> 0).toString(16).toUpperCase()
        : "Closed normally";
    case "restore":
      return b.name + ".dat";
    case "compaction":
      return b.reason + " · " + b.before + " → " + b.after + " tokens";
    case "loop":
      return b.response + " · " + b.action;
    default:
      return b.message || b.reason || pretty(b);
  }
};
function ModelOutput({ body: b }: { body: Record<string, any> }) {
  return (
    <>
      {b.reasoning && (
        <details class="thought" open>
          <summary>
            <Brain />
            Reasoning <ChevronDown />
          </summary>
          <p>{b.reasoning}</p>
        </details>
      )}
      {b.content && <p class="speech">{b.content}</p>}
      {b.call && <pre class="snippet">{b.call}</pre>}
    </>
  );
}
function reportLabel(inspections = 0, captures = 0) {
  return (
    [
      inspections &&
        inspections + (inspections === 1 ? " inspection" : " inspections"),
      captures && captures + (captures === 1 ? " capture" : " captures"),
    ]
      .filter(Boolean)
      .join(" · ") || "Final screen only"
  );
}

function Reports({ output }: { output: Record<string, any> }) {
  const { inspected = [], captures = [] } = output;
  if (!inspected.length && !captures.length) return null;
  return (
    <details class="call reports">
      <summary>
        {reportLabel(inspected.length, captures.length)} <ChevronDown />
      </summary>
      {inspected.map((item: { key: number; screen: string }) => (
        <div>
          <div class="muted">After key {item.key}</div>
          <pre>{item.screen}</pre>
        </div>
      ))}
      {captures.map((item: Record<string, any>) => (
        <div>
          <div class="muted">
            {item.label} · {item.count} {item.count === 1 ? "row" : "rows"}
          </div>
          <pre>{item.lines ? item.lines.join("\n") : pretty(item)}</pre>
        </div>
      ))}
    </details>
  );
}

function ActivityRow({
  event: e,
  seek,
}: {
  event: EventRow;
  seek: Props["seek"];
}) {
  const b = e.body;
  const problem =
    ["error", "interruption", "retry", "loop"].includes(e.kind) ||
    (e.kind === "result" &&
      (b.output.error || b.output.skipped || b.output.interrupted)) ||
    (e.kind === "execution" && (b.exit_code !== 0 || b.interrupted));
  const Icon = problem
    ? TriangleAlert
    : e.kind === "message"
      ? MessageSquare
      : e.kind === "assistant"
        ? Activity
        : e.kind === "tool"
          ? Wrench
          : e.kind === "note"
            ? Notebook
            : e.kind === "file"
              ? Code2
              : e.kind === "checkpoint"
                ? Database
                : SquareTerminal;
  const args = e.kind === "tool" ? parse(b.arguments) : null;
  const name =
    e.kind === "tool"
      ? b.name + (args?.action ? "." + args.action : "")
      : labels[e.kind] || e.kind;
  const intro =
    e.kind === "status"
      ? b.status
      : e.kind === "note" || e.kind === "file"
        ? b.name
        : e.kind === "compaction"
          ? b.reason
          : "";
  return (
    <article class={"entry " + (problem ? "problem" : e.kind)}>
      <div class="entryhead">
        <Icon />
        <b>{name}</b>
        {intro && <span class="dim cut">{intro}</span>}
        <span class="grow" />
        <button
          title={"Replay from event " + e.id}
          class="time"
          onClick={() => seek(e.id)}
        >
          {stamp(e.at)}
        </button>
      </div>
      {e.kind === "assistant" || e.kind === "partial" ? (
        <ModelOutput body={b} />
      ) : e.kind === "tool" ? (
        <details class="call">
          <summary>
            {Array.isArray(args?.keys) ? (
              <div class="keycaps">
                {args.keys.map((k: string) => (
                  <kbd>{String(k)}</kbd>
                ))}
              </div>
            ) : (
              <span class="cut mono">
                {String(
                  args?.command ||
                    args?.name ||
                    args?.query ||
                    args?.summary ||
                    args?.text ||
                    b.arguments,
                )}
              </span>
            )}
            <ChevronDown />
          </summary>
          {args?.guard && <div class="muted">Guard · {String(args.guard)}</div>}
          <pre>{args?.command || pretty(args)}</pre>
        </details>
      ) : e.kind === "execution" ? (
        <CommandResult event={e} seek={seek} />
      ) : e.kind === "result" &&
        (b.output.inspected?.length || b.output.captures?.length) ? (
        <>
          {b.output.mismatch && <p>{describe(e)}</p>}
          <Reports output={b.output} />
        </>
      ) : e.kind === "compaction" ? (
        <p>
          {describe(e)}
          {b.summary && "\n" + b.summary}
        </p>
      ) : e.kind === "status" ? (
        b.reason && <p>{b.reason}</p>
      ) : e.kind === "checkpoint" ? (
        <p>{Object.keys(b.files).join(", ") || "No active save"}</p>
      ) : (
        <p>{describe(e).slice(0, 850)}</p>
      )}
    </article>
  );
}
function ActivityFeed({ data, session, replay, seek, message }: Props) {
  const feed = useRef<HTMLDivElement>(null);
  const [locked, setLocked] = useState(true);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const events = data.events
    .filter((e) => {
      if (e.kind === "assistant") return e.body.content || e.body.reasoning;
      if (e.kind === "result")
        return (
          e.body.output.error ||
          e.body.output.mismatch ||
          e.body.output.skipped ||
          e.body.output.inspected?.length ||
          e.body.output.captures?.length ||
          (e.body.output.interrupted && e.body.name !== "shell")
        );
      if (e.kind === "exit" && !e.body.code) return false;
      return ![
        "input",
        "manifest",
        "backend",
        "command",
        "request",
        "progress",
        "screen",
        "batch",
        "window",
        "runtime",
        "created",
        "process",
        "document",
      ].includes(e.kind);
    })
    .slice(0, 36)
    .reverse();
  const last = data.assistant;
  if (
    last &&
    !events.some((e) => e.id === last.id) &&
    (last.body.reasoning || last.body.content)
  ) {
    events.unshift(last);
    events.sort((a, b) => a.id - b.id);
  }
  useEffect(() => {
    if (feed.current && (locked || replay))
      feed.current.scrollTop = feed.current.scrollHeight;
  }, [
    data.seq,
    session.stream.content,
    session.stream.reasoning,
    session.stream.call,
    locked,
  ]);
  return (
    <>
      <div class="sectionheader">
        <span class="kicker">
          {replay ? "Recorded activity" : "Agent activity"}
        </span>
        <span class="grow" />
        {replay ? (
          <span class="small dim">#{data.seq}</span>
        ) : (
          <span class="inline small phase">
            <span class={"dot " + session.status} />
            {session.phase}
          </span>
        )}
      </div>
      <div
        class="scroll feed"
        ref={feed}
        onScroll={(e) => {
          const el = e.currentTarget;
          setLocked(el.scrollTop + el.clientHeight >= el.scrollHeight - 48);
        }}
      >
        {events.length === 0 && (
          <div class="empty">
            <Activity />
            Model messages and tool calls will appear here.
          </div>
        )}
        {events.map((e) => (
          <ActivityRow key={e.id} event={e} seek={seek} />
        ))}
        {!replay && session.phase === "generating" && (
          <article class="entry assistant">
            <div class="entryhead">
              <Activity />
              <b>Model</b>
              <span class="pulse">•••</span>
            </div>
            <ModelOutput body={session.stream} />
          </article>
        )}
      </div>
      {!locked && !replay && (
        <button class="latest" onClick={() => setLocked(true)}>
          <ArrowDown />
          Latest
        </button>
      )}
      {!replay && (
        <form
          class="composer"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!text.trim() || sending) return;
            setSending(true);
            try {
              await message(text);
              setText("");
              setLocked(true);
            } catch {
            } finally {
              setSending(false);
            }
          }}
        >
          <input
            maxLength={4000}
            value={text}
            onInput={(e) => setText(e.currentTarget.value)}
            aria-label="Message agent"
            placeholder="Send a one-time message…"
          />
          <button
            type="submit"
            aria-label="Send message"
            class="icon primary"
            disabled={sending || !text.trim()}
          >
            <SendHorizontal />
          </button>
        </form>
      )}
    </>
  );
}
function CommandResult({
  event,
  seek,
  selected = false,
}: {
  event: EventRow;
  seek: Props["seek"];
  selected?: boolean;
}) {
  const b = event.body;
  const ok = b.exit_code === 0 && !b.interrupted;
  return (
    <details class="shellRun" open={selected}>
      <summary>
        <span class={ok ? "" : "warntext"}>
          {b.interrupted ? "Interrupted" : "Exit " + (b.exit_code ?? "—")}
        </span>
        <span class="cut mono">{b.line?.split("\n")[0] || "shell"}</span>
        <ChevronDown />
      </summary>
      <div class="small muted">
        {b.seconds?.toFixed(2)} s · {b.sent} keys
        {b.peak_bytes
          ? " · " + (b.peak_bytes / 1048576).toFixed(1) + " MiB peak"
          : ""}
        {b.memory_mib ? " · " + b.memory_mib + " MiB limit" : ""}
        {b.game_calls != null ? " · " + b.game_calls + " game calls" : ""}
      </div>
      {b.line && <pre class="commandLine">{"$ " + b.line}</pre>}
      <pre>{b.output || "(no output)"}</pre>
      {b.interrupted && <p class="warntext">{b.interrupted}</p>}
      {b.snapshot_warning && <p class="warntext">{b.snapshot_warning}</p>}
      <div class="inline">
        <button class="time" onClick={() => seek(event.id)}>
          Replay #{event.id}
        </button>
        {b.start_screen > 0 && (
          <button class="time" onClick={() => seek(b.start_screen)}>
            Before
          </button>
        )}
        {b.end_screen > 0 && (
          <button class="time" onClick={() => seek(b.end_screen)}>
            After
          </button>
        )}
      </div>
    </details>
  );
}
interface LibraryDetail {
  value: any;
  source?: string;
}

function Library({
  data,
  path,
  workspace,
  replay,
  session,
  seek,
  notify,
}: Props & { workspace: boolean }) {
  const [name, setName] = useState("");
  const [detail, setDetail] = useState<
    (LibraryDetail & { revision: number }) | null
  >(null);
  const items = data.items.filter(
    (i) => !["note", "document"].includes(i.kind) === workspace,
  );
  items.sort(
    (a, b) =>
      Number(b.name === "scratchpad") - Number(a.name === "scratchpad") ||
      Number(b.name.startsWith("software/")) -
        Number(a.name.startsWith("software/")) ||
      Number(a.kind === "document") - Number(b.kind === "document") ||
      a.name.localeCompare(b.name),
  );
  const current = items.find((i) => i.kind + "/" + i.name === name) || items[0];
  const revision = current?.revision;
  const loaded = detail?.revision === revision ? detail : null;
  const runs = data.events.filter((e) => e.kind === "execution").slice(0, 8);
  useEffect(() => {
    if (!current) return;
    const controller = new AbortController();
    api<LibraryDetail>(
      path +
        "/item?" +
        new URLSearchParams({
          name: current.name,
          kind: current.kind,
          at: String(current.revision),
        }),
      undefined,
      controller.signal,
    )
      .then((r) => {
        if (!controller.signal.aborted)
          setDetail({ ...r, revision: current.revision });
      })
      .catch((e) => {
        if (!controller.signal.aborted) notify(e.message);
      });
    return () => controller.abort();
  }, [path, revision]);
  const rules = Object.entries(session.triggers || {});
  return (
    <div class="library scroll">
      {workspace && (
        <>
          <div class="sectionheader">
            <span class="kicker">Command results</span>
            <span class="grow" />
            <span class="small dim">/workspace</span>
          </div>
          <div class="usage">
            {runs.map((event) => (
              <CommandResult
                key={event.id}
                event={event}
                seek={seek}
                selected={replay && event.id === data.seq}
              />
            ))}
            {!runs.length && (
              <div class="small muted">
                No recent commands. Search History for earlier runs.
              </div>
            )}
            {!replay && rules.length > 0 && (
              <details class="call">
                <summary>Active triggers · {rules.length}</summary>
                {rules.map(([name, t]) => (
                  <div key={name}>
                    <div class="small">
                      {name} · when “{t.when}” · {t.remaining} left
                    </div>
                    <pre>{t.command}</pre>
                  </div>
                ))}
              </details>
            )}
          </div>
        </>
      )}
      <div class="sectionheader">
        <span class="kicker">
          {workspace ? "Workspace files" : "Agent memory"}
        </span>
        <span class="grow" />
        {items.length} {items.length === 1 ? "entry" : "entries"}
      </div>
      {!current ? (
        <div class="empty">
          {workspace ? <Code2 /> : <Notebook />}
          {workspace
            ? "No saved files at this point."
            : "No notes or documents at this point."}
        </div>
      ) : (
        <>
          <div class="itemlist">
            {items.map((i: Item) => {
              const Icon =
                i.kind === "file"
                  ? Braces
                  : i.kind === "document"
                    ? BookOpen
                    : FileText;
              return (
                <button
                  class={i === current ? "chosen" : ""}
                  key={i.kind + "/" + i.name}
                  onClick={() => setName(i.kind + "/" + i.name)}
                >
                  <Icon />
                  <span class="cut">
                    {workspace && i.kind !== "file" ? "Archived · " : ""}
                    {i.name}
                  </span>
                </button>
              );
            })}
          </div>
          <div class="sectionheader">
            <strong class="cut">{current.name}</strong>
            <span class="grow" />
            <button class="time" onClick={() => seek(current.revision)}>
              Revision #{current.revision}
            </button>
          </div>
          {loaded?.source && (
            <div class="muted small usage">
              {loaded.source === "agent" ? "Agent-authored" : loaded.source}
              {current.kind === "file" &&
                (current.name.startsWith("software/")
                  ? " · Reusable software"
                  : " · Campaign file")}
            </div>
          )}
          <pre class={"noteText " + (!workspace ? "prose" : "")}>
            {!loaded
              ? "Loading…"
              : current.kind === "file"
                ? (loaded.value?.text ??
                  (loaded.value?.base64
                    ? "Binary file"
                    : "Outside preview limit") +
                    " · " +
                    loaded.value?.size +
                    " bytes")
                : current.kind === "script"
                  ? loaded.value.code
                  : pretty(loaded.value)}
          </pre>
        </>
      )}
    </div>
  );
}
function Records({ path, session, notify, seek, replay, data }: Props) {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [hits, setHits] = useState<EventRow[]>([]);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  async function load(before = 0, signal?: AbortSignal) {
    const params = new URLSearchParams({ q, kind, limit: "51" });
    if (before) params.set("before", String(before));
    try {
      setBusy(true);
      const rows = await api<EventRow[]>(
        path + "/events?" + params,
        undefined,
        signal,
      );
      if (signal?.aborted) return;
      setMore(rows.length > 50);
      setHits((prev) => [...(before ? prev : []), ...rows.slice(0, 50)]);
    } catch (e: any) {
      if (!signal?.aborted) notify(e.message);
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => load(0, controller.signal), q ? 230 : 0);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [q, kind, path]);
  return (
    <>
      <div class="searchbar">
        <div class="search">
          <Search />
          <input
            placeholder="Search history"
            type="search"
            aria-label="Search history"
            value={q}
            maxLength={256}
            onInput={(e) => setQ(e.currentTarget.value)}
          />
        </div>
        <select
          aria-label="Event type"
          value={kind}
          onChange={(e) => setKind(e.currentTarget.value)}
        >
          <option value="">All events</option>
          {Object.entries(labels).map(([k, v]) => (
            <option value={k}>{v}</option>
          ))}
        </select>
        <button
          class="icon"
          aria-label="Export history"
          title="Download complete event history"
          onClick={() =>
            download(path, session.id).catch((e) => notify(e.message))
          }
        >
          <Download />
        </button>
      </div>
      <div class="scroll results">
        {replay && data.events.length > 0 && (
          <details class="selected-event" open={false}>
            <summary>
              Event #{data.seq} · {labels[data.events[0].kind]}
              <ChevronDown />
            </summary>
            <pre>{pretty(data.events[0].body)}</pre>
          </details>
        )}
        {!replay && hits[0] && session.seq > hits[0].id && !kind && !q && (
          <button onClick={() => load()}>
            <ArrowUp />
            Refresh recent events
          </button>
        )}
        {hits.map((e) => (
          <button
            key={e.id}
            class={"hit " + (replay && e.id === data.seq ? "chosen" : "")}
            onClick={() => seek(e.id)}
          >
            <div class="inline">
              <b>{labels[e.kind] || e.kind}</b>
              <span class="dim mono">#{e.id}</span>
              <span class="grow" />
              {stamp(e.at)}
            </div>
            <span>{describe(e).slice(0, 220)}</span>
          </button>
        ))}
        {!busy && !hits.length && (
          <div class="empty">
            <Search />
            No matching events
          </div>
        )}
        {more && (
          <button
            class="load"
            disabled={busy}
            onClick={() => load(hits[hits.length - 1].id)}
          >
            Load older events
          </button>
        )}
      </div>
    </>
  );
}

const tabs = [
  ["Activity", Activity],
  ["Notes", Notebook],
  ["Workspace", Code2],
  ["History", History],
] as const;
export function Inspector(props: Props) {
  const [tab, setTab] = useState<string>("Activity");
  return (
    <section class="panel inspector">
      <nav class="inspecttabs">
        {tabs.map(([name, Icon]) => (
          <button
            key={name}
            class={tab === name ? "selected" : ""}
            onClick={() => setTab(name)}
          >
            <Icon />
            {name}
          </button>
        ))}
      </nav>
      {tab === "Activity" ? (
        <ActivityFeed {...props} />
      ) : tab === "History" ? (
        <Records {...props} />
      ) : (
        <Library {...props} key={tab} workspace={tab === "Workspace"} />
      )}
    </section>
  );
}
