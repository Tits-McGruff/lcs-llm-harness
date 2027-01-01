import { render } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import {
  Activity,
  ChartNoAxesColumn,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Clock3,
  Cpu,
  FolderOpen,
  Gamepad2,
  History,
  Keyboard,
  Pause,
  Play,
  Plus,
  Settings2,
  Square,
  Target,
  X,
} from "lucide-preact";
import { api, empty, merge, stream } from "./data";
import type { Host, Snapshot, Session, Notify } from "./data";
import { Dialog, Editor } from "./editor";
import { Terminal, Metrics, Timeline } from "./terminal";
import { Inspector } from "./inspector";
import { Comparison } from "./comparison";

function Brand() {
  return (
    <div class="brand">
      <img src="/static/mark.svg" width={32} height={32} alt="" />
      <b>LCS</b>
      <span>Agent Lab</span>
    </div>
  );
}
function Unlock({ login, error }: { login: () => void; error: string }) {
  const [token, setToken] = useState("");
  return (
    <div class="unlock">
      <form
        class="panel"
        onSubmit={(e) => {
          e.preventDefault();
          sessionStorage.setItem("token", token.trim());
          login();
        }}
      >
        <Brand />
        <h1>Connect to the dashboard</h1>
        <p>Paste the access code printed by the launcher on your game PC.</p>
        <label>
          Access code
          <input
            autoFocus
            required
            type="password"
            autoComplete="off"
            value={token}
            onInput={(e) => setToken(e.currentTarget.value)}
          />
        </label>
        {error && (
          <span class="warntext" role="alert">
            {error}
          </span>
        )}
        <button class="primary">
          Connect <ChevronRight />
        </button>
      </form>
    </div>
  );
}

function Room({
  id,
  edit,
  notify,
  update,
}: {
  id: string;
  edit: (s: Session) => void;
  notify: Notify;
  update: () => void;
}) {
  const [session, setSession] = useState<Session>();
  const [live, setLive] = useState<Snapshot>(empty);
  const [at, seek] = useState<number | null>(null);
  const [record, setRecord] = useState<Snapshot>(empty);
  const [error, setError] = useState("");
  const [action, setAction] = useState("");
  const [stop, setStop] = useState(false);
  const [discard, setDiscard] = useState(false);
  const [objective, expand] = useState(false);
  const path = "campaigns/" + id;
  const tail = useRef(Promise.resolve());
  useEffect(() => {
    const c = new AbortController();
    let retry: number;
    async function connect() {
      let first = true;
      try {
        await stream(path, c.signal, (packet) => {
          if (c.signal.aborted) return;
          setSession(packet.state);
          const initial = first;
          setLive((old) => merge(initial ? empty : old, packet));
          first = false;
          setError("");
        });
      } catch {}
      if (!c.signal.aborted) {
        setError("Dashboard disconnected. Reconnecting…");
        retry = window.setTimeout(connect, 2000);
      }
    }
    connect();
    return () => {
      c.abort();
      clearTimeout(retry);
    };
  }, [id]);
  useEffect(() => {
    if (at === null) return;
    const c = new AbortController();
    api<Snapshot>(path + "/replay/" + at, undefined, c.signal)
      .then((d) => {
        if (!c.signal.aborted) setRecord(d);
      })
      .catch((e) => {
        if (!c.signal.aborted) notify(e.message);
      });
    return () => c.abort();
  }, [at, id]);
  const replay = at !== null;
  const data = replay ? record : live;
  const control = async (kind: string) => {
    setAction(kind);
    try {
      await tail.current;
      const res = await api<Session>(path + "/control/" + kind, {});
      setSession(res);
      update();
      setStop(false);
      setDiscard(false);
    } catch (e: any) {
      if (kind === "stop" && e.message.includes("discard")) setDiscard(true);
      else notify(e.message);
    } finally {
      setAction("");
    }
  };
  function send(keys: string[]) {
    tail.current = tail.current
      .then(async () => {
        await api(path + "/keys", { keys });
      })
      .catch((e) => notify(e.message));
  }
  if (!session)
    return <main class="empty">{error || "Opening recording…"}</main>;
  const running = session.status === "running";
  const manual = session.status === "manual";
  const busy = !!action || session.status === "starting";
  const resume =
    session.status === "ready"
      ? "Start"
      : manual
        ? "Return to agent"
        : "Resume";
  return (
    <main>
      <div class="summary">
        <div class="identity">
          <div class="inline">
            <h1 class="cut">{session.config.name}</h1>
            <span class={"tag " + session.status}>
              <span class={"dot " + session.status} />
              {session.status}
            </span>
          </div>
          <div class="subtitle">
            <span class="inline">
              <Gamepad2 />
              Liberal Crime Squad 4.12.68
            </span>
            <i />
            <span class="inline cut">
              <Cpu />
              {session.config.model}
            </span>
          </div>
        </div>
        <div class="controls">
          <button
            class="primary"
            disabled={busy}
            onClick={() => control(running ? "pause" : "resume")}
          >
            {running ? <Pause /> : <Play />}
            {busy ? "Working…" : running ? "Pause" : resume}
          </button>
          {!manual && (
            <button
              disabled={busy}
              onClick={() => {
                seek(null);
                control("manual");
              }}
            >
              <Keyboard />
              Take control
            </button>
          )}
          <button
            class="stop"
            disabled={busy || ["stopped", "ready"].includes(session.status)}
            onClick={() => setStop(true)}
          >
            <Square />
            Stop
          </button>
          <button
            class="icon"
            aria-label="Campaign settings"
            title="Campaign settings"
            onClick={() => edit(session)}
          >
            <Settings2 />
          </button>
        </div>
      </div>
      <button
        class={"objective " + (objective ? "expanded" : "")}
        onClick={() => expand(!objective)}
        title="Show or hide the full objective"
      >
        <Target />
        <b>Objective</b>
        <span>{session.config.objective}</span>
        <ChevronDown />
      </button>
      {(error || session.reason) && (
        <div
          class={
            "notice " +
            (error || session.reason.includes("Error") ? "warntext" : "")
          }
        >
          <CircleAlert />
          <span>{error || session.reason}</span>
          {session.saves.length > 0 && (
            <span class="saves">{session.saves.join(", ")}</span>
          )}
        </div>
      )}
      <div class="workspace">
        <section class="stage">
          {replay && (
            <Timeline
              path={path}
              at={at}
              end={live.seq}
              time={data.events[0]?.at}
              onSeek={seek}
            />
          )}
          <Terminal
            session={session}
            data={data}
            replay={replay}
            onSend={send}
          />
          <div class="statsheader">
            <span class="kicker">
              <Activity />
              Campaign totals
            </span>
            <span class="small dim">
              {session.stats.tools} tool calls · {session.stats.commands} shell
              runs
              {session.stats.peak_bytes > 0 &&
                " · " +
                  (session.stats.peak_bytes / 1048576).toFixed(1) +
                  " MiB peak"}
            </span>
            <span class="grow" />
            {!replay && (
              <button class="ghost replaybutton" onClick={() => seek(live.seq)}>
                <History />
                Replay
              </button>
            )}
          </div>
          <Metrics session={session} />
          {!replay && session.progress?.base && (
            <div
              class="progress-row"
              aria-label="Last verified game observations"
            >
              <button onClick={() => seek(session.progress!.base!.screen)}>
                Base · {session.progress.base.date} · $
                {session.progress.base.money.toLocaleString()}
              </button>
              {session.progress.review && (
                <button onClick={() => seek(session.progress!.review!.screen)}>
                  Active · {session.progress.review.active}{" "}
                  {session.progress.review.last_base_date &&
                    "on " + session.progress.review.last_base_date}
                </button>
              )}
              {session.progress.agenda && (
                <button onClick={() => seek(session.progress!.agenda!.screen)}>
                  Elite laws · {session.progress.agenda.elite_laws ?? "?"}/22
                </button>
              )}
              {session.progress.ending && (
                <button onClick={() => seek(session.progress!.ending!.screen)}>
                  {session.progress.ending.outcome}
                </button>
              )}
            </div>
          )}
        </section>
        <Inspector
          path={path}
          data={data}
          session={session}
          replay={replay}
          seek={seek}
          notify={notify}
          message={async (text) => {
            try {
              await api(path + "/amend", { message: text });
            } catch (e: any) {
              notify(e.message);
              throw e;
            }
          }}
        />
      </div>
      {stop && (
        <Dialog
          title={discard ? "Unsaved progress" : "Stop campaign?"}
          close={() => {
            setStop(false);
            setDiscard(false);
          }}
        >
          <p class="modalcopy">
            {discard
              ? "This menu cannot save. Take control, return to base, then stop again to save. Forcing an exit loses progress since the last native save."
              : "The agent will pause and the harness will exit LCS from the base or title screen. At other screens it will leave the game open. Campaign history and notes are retained."}
          </p>
          <div class="modalfoot">
            <button
              class="ghost"
              disabled={busy}
              onClick={() => {
                setStop(false);
                setDiscard(false);
              }}
            >
              Cancel
            </button>
            <span class="grow" />
            {discard && (
              <button disabled={busy} onClick={() => control("manual")}>
                Take control
              </button>
            )}
            <button
              class="danger"
              disabled={busy}
              onClick={() => control(discard ? "discard" : "stop")}
            >
              {discard ? "Discard unsaved play" : "Stop campaign"}
            </button>
          </div>
        </Dialog>
      )}
    </main>
  );
}

function App() {
  const [host, setHost] = useState<Host>();
  const [id, setId] = useState("");
  const [unlock, setUnlock] = useState(false);
  const [loginError, setLoginError] = useState("");
  const [toast, notify] = useState("");
  const [editor, show] = useState<"new" | Session>();
  const [menu, drop] = useState(false);
  const [compare, setCompare] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  async function refresh(initial = false) {
    try {
      const next = await api<Host>("setup");
      setHost(next);
      setUnlock(false);
      setLoginError("");
      if (initial) {
        const prev = localStorage.getItem("campaign");
        const choice =
          next.campaigns.find((c) => c.id === prev) || next.campaigns[0];
        if (choice) setId(choice.id);
        else show("new");
      }
    } catch (e: any) {
      if (e.message === "Access code required") {
        setUnlock(true);
        setLoginError(
          sessionStorage.getItem("token") ? "Check your access code." : "",
        );
      } else notify(e.message);
    }
  }
  useEffect(() => {
    refresh(true);
  }, []);
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => notify(""), 6500);
      return () => clearTimeout(t);
    }
  }, [toast]);
  useEffect(() => {
    function dismiss(e: MouseEvent) {
      if (!menuRef.current?.contains(e.target as Node)) drop(false);
    }
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape") drop(false);
    }
    document.addEventListener("click", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("click", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, []);
  function select(id: string) {
    drop(false);
    setId(id);
    localStorage.setItem("campaign", id);
  }
  if (unlock) return <Unlock login={() => refresh(true)} error={loginError} />;
  if (!host)
    return (
      <main class="empty">
        {toast || "Connecting…"}
        <button onClick={() => refresh(true)}>Retry</button>
      </main>
    );
  const current = host.campaigns.find((c) => c.id === id);
  return (
    <>
      <header>
        <div class="topbar">
          <Brand />
          <span class="divider" />
          <div class="chooser" ref={menuRef}>
            <button
              class="ghost"
              onClick={() => {
                if (!menu) refresh();
                drop(!menu);
              }}
              aria-expanded={menu}
            >
              <FolderOpen />
              Campaigns
              <ChevronDown />
            </button>
            {menu && (
              <div class="dropdown panel">
                <div class="sectionheader">
                  <b>Campaigns</b>
                  <span class="grow" />
                  {host.campaigns.length}
                </div>
                {host.campaigns.length > 0 && (
                  <button
                    class="comparelink"
                    onClick={() => {
                      drop(false);
                      setCompare(true);
                    }}
                  >
                    <ChartNoAxesColumn /> Compare campaigns
                  </button>
                )}
                {host.campaigns.map((c) => (
                  <button
                    class={id === c.id ? "chosen" : ""}
                    onClick={() => select(c.id)}
                  >
                    <span class={"dot " + c.status} />
                    <span>
                      <b class="cut">{c.config.name}</b>
                      <small class="cut">
                        {c.config.model} ·{" "}
                        {new Date(c.updated * 1000).toLocaleDateString()}
                      </small>
                    </span>
                    <span class="grow" />
                    {c.stats?.turns ?? 0} turns
                  </button>
                ))}
                {!host.campaigns.length && <p>No campaigns yet.</p>}
              </div>
            )}
          </div>
          <span class="grow" />
          <button
            class="create"
            onClick={() => {
              refresh();
              show("new");
            }}
            aria-label="New campaign"
          >
            <Plus />
            <span>New campaign</span>
          </button>
        </div>
      </header>
      {current ? (
        <Room
          key={id}
          id={id}
          edit={show}
          notify={notify}
          update={() => refresh()}
        />
      ) : (
        <main class="welcome panel">
          <Gamepad2 />
          <h1>Launch your first campaign</h1>
          <p>
            Choose a local model, set an objective and watch it play Liberal
            Crime Squad.
          </p>
          <button class="primary" onClick={() => show("new")}>
            <Plus /> New campaign
          </button>
        </main>
      )}
      {compare && (
        <Comparison
          campaigns={host.campaigns}
          close={() => setCompare(false)}
          select={(id) => {
            select(id);
            setCompare(false);
          }}
        />
      )}
      {editor && (
        <Editor
          host={host}
          current={editor === "new" ? undefined : editor.config}
          close={() => show(undefined)}
          save={async (payload, start) => {
            const path =
              editor === "new" ? "campaigns" : "campaigns/" + id + "/amend";
            const session = await api<Session>(path, payload);
            show(undefined);
            await refresh();
            select(session.id);
            if (start)
              try {
                await api("campaigns/" + session.id + "/control/start", {});
              } catch (e: any) {
                notify(e.message);
              }
          }}
        />
      )}
      {toast && (
        <div class="toast" role="alert">
          <CircleAlert />
          {toast}
          <button class="icon" onClick={() => notify("")}>
            <X />
          </button>
        </div>
      )}
    </>
  );
}
render(<App />, document.getElementById("app")!);
