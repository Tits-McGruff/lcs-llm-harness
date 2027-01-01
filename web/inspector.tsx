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
  script: "Python script",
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
  procedure: "Procedure",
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
      return b.name + " · " + pretty(b.output);
    case "status":
      return b.status + " " + b.reason;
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
    (e.kind === "result" && (b.output.error || b.output.skipped));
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
            : e.kind === "procedure"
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
      : e.kind === "note" || e.kind === "procedure"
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
          <pre>{pretty(args)}</pre>
        </details>
      ) : e.kind === "result" && b.output.rehearsal ? (
        <details class="call">
          <summary>
            Rehearsal · {b.output.matched_keys} matched · no live input{" "}
            <ChevronDown />
          </summary>
          {b.output.interrupted && (
            <div class="warntext">{b.output.interrupted}</div>
          )}
          <Reports output={b.output} />
          <button class="time" onClick={() => seek(b.output.start_screen)}>
            View start #{b.output.start_screen}
          </button>
        </details>
      ) : e.kind === "result" &&
        (b.output.inspected?.length || b.output.captures?.length) ? (
        <Reports output={b.output} />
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
          e.body.output.skipped ||
          e.body.output.inspected?.length ||
          e.body.output.captures?.length ||
          e.body.output.rehearsal
        );
      if (e.kind === "exit" && !e.body.code) return false;
      return ![
        "input",
        "manifest",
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
interface LibraryDetail {
  value: unknown;
  source?: string;
  runs?: {
    id: number;
    state: string;
    sent?: number | null;
    reason?: string;
    inspections?: number;
    captures?: number;
  }[];
}

function Library({
  data,
  path,
  procedures,
  replay,
  seek,
  notify,
}: Props & { procedures: boolean }) {
  const [name, setName] = useState("");
  const [detail, setDetail] = useState<
    (LibraryDetail & { revision: number }) | null
  >(null);
  const items = data.items.filter(
    (i) => ["script", "procedure"].includes(i.kind) === procedures,
  );
  items.sort(
    (a, b) =>
      Number(b.name === "scratchpad") - Number(a.name === "scratchpad") ||
      Number(a.kind === "document") - Number(b.kind === "document"),
  );
  const current = items.find((i) => i.kind + "/" + i.name === name) || items[0];
  const revision = current?.revision;
  const loaded = detail?.revision === revision ? detail : null;
  const lastRun =
    procedures &&
    data.events.find(
      (e) =>
        (e.kind === "result" && e.body.name === "procedure") ||
        (e.kind === "batch" && e.body.procedure),
    )?.id;
  const refresh = procedures && replay ? data.seq : lastRun;
  const selected =
    replay && loaded?.runs?.some((run) => run.id === data.seq)
      ? data.events.find((e) => e.id === data.seq && e.kind === "result")?.body
          .output
      : undefined;
  useEffect(() => {
    if (!current) return;
    const controller = new AbortController();
    api<LibraryDetail>(
      path +
        "/item?" +
        new URLSearchParams({
          name: current.name,
          kind: current.kind,
          at: String(procedures ? data.seq : current.revision),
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
  }, [path, revision, refresh, replay]);
  if (!current)
    return (
      <div class="empty">
        {procedures ? <Code2 /> : <Notebook />}
        {procedures
          ? "No saved procedures or Python scripts at this point."
          : "No notes or documents at this point."}
      </div>
    );
  return (
    <div class="library scroll">
      <div class="sectionheader">
        <span class="kicker">
          {procedures ? "Procedures and scripts" : "Agent memory"}
        </span>
        <span class="grow" />
        {items.length} {items.length === 1 ? "entry" : "entries"}
      </div>
      <div class="itemlist">
        {items.map((i: Item) => {
          const Icon =
            i.kind === "procedure"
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
                {i.kind === "script"
                  ? "Py · "
                  : i.kind === "record"
                    ? "Data · "
                    : ""}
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
      {procedures && loaded?.runs && (
        <div class="usage small">
          <div class="muted">
            {loaded.source === "agent" ? "Agent-authored" : "Inherited"} ·{" "}
            {loaded.runs.length
              ? "Recent runs of this revision"
              : "No runs of this revision yet"}
          </div>
          {loaded.runs.map((run) => (
            <button key={run.id} class="ghost" onClick={() => seek(run.id)}>
              <History />
              <span>
                {run.state}
                {run.sent != null &&
                  " · " + run.sent + (run.sent === 1 ? " key" : " keys")}
                {run.state === "Finished" &&
                  " · " + reportLabel(run.inspections, run.captures)}
                {run.reason && <small>{run.reason}</small>}
              </span>
              <span class="grow" />
              <span class="time">#{run.id}</span>
            </button>
          ))}
          {selected && <Reports output={selected} key={data.seq} />}
        </div>
      )}
      {loaded?.source && !loaded.runs && (
        <div class="muted small">{loaded.source}</div>
      )}
      <pre class={"noteText " + (!procedures ? "prose" : "")}>
        {loaded
          ? current.kind === "script"
            ? (loaded.value as { code: string }).code
            : pretty(loaded.value)
          : "Loading…"}
      </pre>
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
  ["Procedures", Code2],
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
        <Library {...props} key={tab} procedures={tab === "Procedures"} />
      )}
    </section>
  );
}
