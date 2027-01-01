import { useEffect, useRef, useState } from "preact/hooks";
import { memo } from "preact/compat";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  ArrowRightToLine,
  Clock3,
  CornerDownLeft,
  Delete,
  FastForward,
  Keyboard,
  Maximize2,
  Minimize2,
  Monitor,
  Pause,
  Play,
  Radio,
  Rewind,
  SkipBack,
  SkipForward,
  Timer,
} from "lucide-preact";
import { api, compact, elapsed, stamp } from "./data";
import type { Frame, Session, Snapshot, EventRow } from "./data";

const colors = [
  "#070a10",
  "#3756b5",
  "#1c9d57",
  "#15a9ab",
  "#bc3e46",
  "#aa529d",
  "#bf9c3a",
  "#c3ccda",
  "#778498",
  "#739fff",
  "#51ef80",
  "#5cebf9",
  "#ff666b",
  "#f699f6",
  "#ffe16d",
  "#f6f8ff",
];

export const Display = memo(({ frame }: { frame: Frame }) => {
  const rows = frame.lines.map((s) => s.padEnd(frame.width, " "));
  return (
    <div class="viewport">
      <pre
        class="gridtext"
        style={{ "--cols": frame.width }}
        aria-label="Terminal screen"
      >
        {rows.map((s, y) => {
          const paint = Array(frame.width).fill(7);
          for (const [r, x, n, a] of frame.runs)
            if (r === y) paint.fill(a, x, x + n);
          if (frame.cursor && frame.cursor[1] === y)
            paint[frame.cursor[0]] = 0x70;
          const spans = [];
          let start = 0;
          for (let x = 1; x <= frame.width; x++)
            if (paint[start] !== paint[x] || x === frame.width) {
              const a = paint[start];
              spans.push(
                <span
                  style={{
                    color: colors[a & 15],
                    backgroundColor: colors[a >> 4],
                  }}
                >
                  {s.slice(start, x)}
                </span>,
              );
              start = x;
            }
          return (
            <span class="row" key={y}>
              {spans}
              {y < rows.length - 1 ? "\n" : ""}
            </span>
          );
        })}
      </pre>
    </div>
  );
});

interface TerminalProps {
  data: Snapshot;
  session: Session;
  replay: boolean;
  onSend: (keys: string[]) => void;
}
export function Terminal({ data, session, replay, onSend }: TerminalProps) {
  const [zoom, setZoom] = useState(false);
  const [scale, setScale] = useState(1);
  const [text, setText] = useState("");
  const keyboard = useRef<HTMLDivElement>(null);
  const frame: Frame | undefined = data.screen?.body.screen;
  const manual = session.status === "manual" && !replay;
  useEffect(() => {
    if (manual) keyboard.current?.focus({ preventScroll: true });
  }, [manual]);
  useEffect(() => {
    const exit = (e: KeyboardEvent) => {
      if (e.key === "Escape" && zoom && !manual) setZoom(false);
    };
    window.addEventListener("keydown", exit);
    return () => window.removeEventListener("keydown", exit);
  }, [zoom, manual]);
  const latest = data.events
    .filter((e) => e.kind === "input")
    .slice(0, 7)
    .reverse();
  return (
    <div
      class={
        "terminal panel" + (zoom ? " zoom" : "") + (manual ? " manual" : "")
      }
    >
      <div class="toolbar">
        <span class="title">
          <Monitor />
          Terminal
        </span>
        <span class="small mono dim">
          {frame ? frame.width + " × " + frame.lines.length : "80 × 25"}
        </span>
        <span class="grow" />
        {manual ? (
          <span class="tag manual">Keyboard active</span>
        ) : replay ? (
          <span class="tag replay">
            <Rewind /> Replay
          </span>
        ) : session.connected ? (
          <span class="muted small">
            <span class="dot online" /> Connected
          </span>
        ) : (
          <span class="dim small">{frame ? "Last screen" : "Offline"}</span>
        )}
        {zoom && (
          <button
            class="scale"
            aria-label="Terminal magnification"
            onClick={() => setScale(scale === 1 ? 1.5 : scale === 1.5 ? 2 : 1)}
          >
            {scale}×
          </button>
        )}
        <button
          class="icon"
          aria-label={zoom ? "Restore terminal" : "Expand terminal"}
          title="Expand terminal"
          onClick={() => {
            setScale(1);
            setZoom(!zoom);
          }}
        >
          {zoom ? <Minimize2 /> : <Maximize2 />}
        </button>
      </div>
      <div
        class={"console" + (zoom && scale !== 1 ? " magnified" : "")}
        style={{ "--scale": scale }}
        tabIndex={manual ? 0 : -1}
        ref={keyboard}
        onClick={() => manual && keyboard.current?.focus()}
        onKeyDown={(e) => {
          if (!manual || e.altKey || e.metaKey || e.ctrlKey || e.repeat) return;
          const key = e.key.replace(/^Arrow/, "");
          if (
            key.length === 1 ||
            /^(Escape|Enter|Tab|Backspace|Up|Down|Left|Right|Home|End|Delete|Insert|PageUp|PageDown|F([1-9]|1[0-2]))$/.test(
              key,
            )
          ) {
            e.preventDefault();
            onSend([key]);
          }
        }}
      >
        {frame ? (
          <Display frame={frame} />
        ) : (
          <div class="idle">
            <Monitor size={34} />
            <strong>
              {session.status === "starting"
                ? "Connecting to LCS…"
                : replay
                  ? "Before first observation"
                  : "Waiting for launch"}
            </strong>
            {!replay && (
              <span>Start the agent or take control to open the game.</span>
            )}
          </div>
        )}
      </div>
      {manual ? (
        <div class="manualbar">
          <div class="inline keys">
            <button onClick={() => onSend(["Esc"])}>Esc</button>
            <button onClick={() => onSend(["Tab"])} title="Tab">
              <ArrowRightToLine />
            </button>
            <button onClick={() => onSend(["Space"])}>Space</button>
            <button onClick={() => onSend(["Enter"])}>
              Enter <CornerDownLeft />
            </button>
            <button
              aria-label="Backspace"
              onClick={() => onSend(["Backspace"])}
            >
              <Delete />
            </button>
            {[
              [ArrowLeft, "Left"],
              [ArrowUp, "Up"],
              [ArrowDown, "Down"],
              [ArrowRight, "Right"],
            ].map(([Icon, key]: any) => (
              <button key={key} aria-label={key} onClick={() => onSend([key])}>
                <Icon />
              </button>
            ))}
          </div>
          <form
            class="inline"
            onSubmit={(e) => {
              e.preventDefault();
              if (text) {
                onSend(["text:" + text]);
                setText("");
              }
            }}
          >
            <input
              aria-label="Literal keys"
              maxLength={128}
              value={text}
              onInput={(e) => setText(e.currentTarget.value)}
              placeholder="Type here on mobile, or click the console and use your keyboard"
            />
            <button type="submit" disabled={!text}>
              Send keys
            </button>
          </form>
        </div>
      ) : (
        <div class="terminalfoot">
          <span class="inline dim">
            <Keyboard /> Last keys
          </span>
          <div class="keycaps">
            {latest.length ? (
              latest.map((e) => (
                <kbd key={e.id}>
                  {e.body.key === " " ? "Space" : e.body.key}
                </kbd>
              ))
            ) : (
              <span class="dim">—</span>
            )}
          </div>
          <div class="grow" />
          <span title="Last screen received" class="inline mono dim">
            {data.screen && (
              <>
                <Clock3 />
                {stamp(data.screen.at)}
              </>
            )}
          </span>
        </div>
      )}
    </div>
  );
}

export function Metrics({ session: s }: { session: Session }) {
  const stat = s.stats;
  const budget = s.config.context;
  const used = s.context_used || stat.last_prompt + stat.last_completion;
  const percent = Math.min(100, Math.round((used / budget) * 100));
  const ratio = stat.batches ? stat.keys / stat.batches : 0;
  return (
    <section class="panel stats">
      <div class="stat">
        <span>Runtime</span>
        <b>{elapsed(stat.runtime)}</b>
        <small>{stat.turns} turns</small>
      </div>
      <div class="stat">
        <span>Generation</span>
        <b>
          {stat.last_speed.toFixed(1)} <i>t/s</i>
        </b>
        <small>
          {(stat.completion / Math.max(0.001, stat.generation_seconds)).toFixed(
            1,
          )}{" "}
          avg
        </small>
      </div>
      <div
        class="stat"
        title={
          stat.prompt +
          " prompt · " +
          stat.completion +
          " completion · " +
          stat.cached +
          " cached · " +
          stat.estimated +
          " estimated turns"
        }
      >
        <span>Tokens {stat.estimated ? "≈" : ""}</span>
        <b>{compact(stat.prompt + stat.completion)}</b>
        <small>
          {compact(stat.prompt)} in · {compact(stat.completion)} out
        </small>
      </div>
      <div class="stat">
        <span>Context</span>
        <b>{percent}%</b>
        <small>
          {compact(used)} / {compact(budget)}
        </small>
        <div class="gauge">
          <i style={{ width: percent + "%" }} />
        </div>
      </div>
      <div class="stat">
        <span>Resets</span>
        <b>{stat.resets}</b>
        <small>{stat.retries} retries</small>
      </div>
      <div class="stat">
        <span>Keys / batch</span>
        <b>{ratio.toFixed(1)}</b>
        <small>
          {stat.keys} keys · {stat.batches} calls
        </small>
      </div>
    </section>
  );
}

interface TimelineProps {
  at: number;
  end: number;
  path: string;
  onSeek: (at: number | null) => void;
  time?: number;
}
export function Timeline({ at, end, path, onSeek, time }: TimelineProps) {
  const [play, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [unit, setUnit] = useState("screen");
  const seek = (n: number) => onSeek(Math.max(1, Math.min(n, end)));
  async function step(dir: number, signal?: AbortSignal) {
    const entries = await api<EventRow[]>(
      path +
        "/events?limit=1&kind=" +
        unit +
        (dir === 1 ? "&forward=true&after=" : "&before=") +
        at,
      undefined,
      signal,
    );
    if (!entries.length) setPlaying(false);
    if (!signal?.aborted) seek(entries[0]?.id ?? (dir === 1 ? end : 1));
  }
  useEffect(() => {
    if (!play) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (at === end) setPlaying(false);
      else step(1, controller.signal).catch(() => setPlaying(false));
    }, 1000 / speed);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [play, speed, at, unit]);
  return (
    <div class="timeline panel">
      <div class="inline">
        <span class="title">
          <Timer />
          Replay
        </span>
        <span class="mono small">
          #{at} <span class="dim">/ {end}</span>
        </span>
        <span class="small mono muted">{time && stamp(time)}</span>
        <div class="grow" />
        <button class="mint ghost" onClick={() => onSeek(null)}>
          <Radio />
          Back to live
        </button>
      </div>
      <input
        type="range"
        aria-label="Replay position"
        min="1"
        max={end}
        value={at}
        onInput={(e) => {
          setPlaying(false);
          seek(+e.currentTarget.value);
        }}
      />
      <div class="inline transport">
        <button class="icon" aria-label="First event" onClick={() => seek(1)}>
          <SkipBack />
        </button>
        <button class="icon" aria-label="Previous" onClick={() => step(-1)}>
          <Rewind />
        </button>
        <button
          class="primary icon"
          aria-label={play ? "Pause replay" : "Play replay"}
          onClick={() => {
            if (at === end) seek(1);
            setPlaying(!play);
          }}
        >
          {play ? <Pause /> : <Play />}
        </button>
        <button class="icon" aria-label="Next" onClick={() => step(1)}>
          <FastForward />
        </button>
        <button class="icon" aria-label="Last event" onClick={() => seek(end)}>
          <SkipForward />
        </button>
        <span class="grow" />
        <select
          aria-label="Replay step"
          value={unit}
          onChange={(e) => setUnit(e.currentTarget.value)}
        >
          <option value="screen">Screen</option>
          <option value="assistant">Turn</option>
          <option value="tool">Tool call</option>
          <option value="note">Note edit</option>
          <option value="file">Workspace file</option>
          <option value="execution">Command result</option>
          <option value="progress">Game progress</option>
          <option value="compaction">Reset</option>
          <option value="loop">Loop</option>
          <option value="checkpoint">Save</option>
          <option value="message">Guidance</option>
          <option value="">Event</option>
        </select>
        <select
          aria-label="Replay speed"
          value={speed}
          onChange={(e) => setSpeed(Number(e.currentTarget.value))}
        >
          {[0.5, 1, 2, 4, 8].map((x) => (
            <option value={x}>{x}×</option>
          ))}
        </select>
      </div>
    </div>
  );
}
