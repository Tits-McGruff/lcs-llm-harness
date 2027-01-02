import { useState, useEffect, useRef } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { ChevronDown, Play, RefreshCw, X } from "lucide-preact";
import { api } from "./data";
import type { Experiment, Host, Notify } from "./data";

export function Dialog({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ComponentChildren;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-label={title}
    >
      <div class="modalhead">
        <h2>{title}</h2>
        <button class="icon" onClick={close} aria-label="Close">
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}

interface EditorProps {
  host: Host;
  current?: Experiment;
  close: () => void;
  save: (payload: object, start: boolean) => Promise<void>;
}

export function Editor({ host, current, close, save }: EditorProps) {
  const [form, set] = useState<Experiment>(
    current || {
      ...host.defaults,
      name: "Campaign " + String(host.campaigns.length + 1).padStart(2, "0"),
    },
  );
  const [manual, setManual] = useState(false);
  const [documents, setDocs] = useState("");
  const [checkpoint, setCheckpoint] = useState("");
  const available = host.campaigns.filter((c) => c.can_copy_save);
  const [parent, inherit] = useState("");
  const [notes, setNotes] = useState(false);
  const [knowledge, setKnowledge] = useState(true);
  const [software, setSoftware] = useState(true);
  const [models, setModels] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [modelHelp, help] = useState("");
  const [reload, refresh] = useState(0);
  const [start, startNow] = useState(true);
  const patch = (values: Partial<Experiment>) =>
    set((old) => ({ ...old, ...values }));
  useEffect(() => {
    const c = new AbortController();
    setModels([]);
    help("Checking endpoint…");
    api<string[]>(
      "models?profile=" + encodeURIComponent(form.profile),
      undefined,
      c.signal,
    )
      .then((items) => {
        if (!c.signal.aborted) {
          setModels(items);
          help(
            items.length
              ? items.length + " available models"
              : "Enter the model ID from your server",
          );
        }
      })
      .catch((e) => {
        if (!c.signal.aborted) help(e.message);
      });
    return () => c.abort();
  }, [form.profile, reload]);
  const number = (
    label: string,
    key: keyof Experiment,
    min: number,
    max: number,
    step = 1,
    nullable = false,
  ) => (
    <label>
      {label}
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={form[key] ?? ""}
        required={!nullable}
        placeholder="Server default"
        onChange={(e) =>
          patch({
            [key]:
              e.currentTarget.value === ""
                ? null
                : Number(e.currentTarget.value),
          })
        }
      />
    </label>
  );
  return (
    <Dialog
      title={current ? "Campaign settings" : "New campaign"}
      close={close}
    >
      <form
        class="editor"
        onSubmit={async (e) => {
          e.preventDefault();
          setError("");
          setBusy(true);
          try {
            await save(
              current
                ? { config: form }
                : {
                    config: form,
                    checkpoint_from: checkpoint || null,
                    manual,
                    documents,
                    inherit_from: parent || null,
                    inherit_notes: !!parent && notes,
                    inherit_knowledge: !!parent && knowledge && !notes,
                    inherit_software: !!parent && software,
                  },
              !current && start,
            );
          } catch (e: any) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <div class="editorbody">
          {!host.game && !current && (
            <div class="warning">
              LCS was not detected. Set game_dir in harness.local.toml and
              restart the server.
            </div>
          )}
          {!current && host.campaigns.length > 0 && (
            <label>
              Copy settings from
              <select
                onChange={(e) => {
                  const prior = host.campaigns.find(
                    (c) => c.id === e.currentTarget.value,
                  );
                  set({ ...(prior?.config || host.defaults), name: form.name });
                }}
              >
                <option value="">Default settings</option>
                {host.campaigns.map((c) => (
                  <option value={c.id} key={c.id}>
                    {c.config.name} · {c.id.slice(0, 6)}
                  </option>
                ))}
              </select>
              <small>
                Copy the objective, prompt and model settings. Choose any
                inherited knowledge separately.
              </small>
            </label>
          )}
          <label>
            Campaign name
            <input
              name="name"
              maxLength={100}
              required
              value={form.name}
              onInput={(e) => patch({ name: e.currentTarget.value })}
            />
          </label>
          <label>
            Objective
            <textarea
              name="objective"
              required
              rows={3}
              maxLength={4000}
              value={form.objective}
              onInput={(e) => patch({ objective: e.currentTarget.value })}
            />
          </label>
          <div class="pair">
            <label>
              Endpoint
              <select
                name="profile"
                value={form.profile}
                onChange={(e) => {
                  const profile = e.currentTarget.value;
                  patch({
                    profile,
                    model: host.profiles[profile].model,
                    context: host.profiles[profile].context,
                  });
                }}
              >
                {Object.keys(host.profiles).map((name) => (
                  <option value={name}>{name}</option>
                ))}
              </select>
              <small>{host.profiles[form.profile]?.endpoint}</small>
            </label>
            <label>
              Model
              <div class="inline">
                <input
                  list="models"
                  name="model"
                  required
                  value={form.model}
                  maxLength={200}
                  onInput={(e) => patch({ model: e.currentTarget.value })}
                />
                <datalist id="models">
                  {models.map((m) => (
                    <option value={m} />
                  ))}
                </datalist>
                <button
                  type="button"
                  class="icon"
                  aria-label="Refresh models"
                  onClick={() => refresh(reload + 1)}
                >
                  <RefreshCw />
                </button>
              </div>
              <small>{modelHelp}</small>
            </label>
          </div>
          {!current && (
            <details class="fold">
              <summary>
                <b>Knowledge &amp; inheritance</b>
                <span class="muted small">
                  {manual || documents || parent ? "Custom" : "Blind"}
                </span>
                <ChevronDown />
              </summary>
              <div class="foldbody">
                <label>
                  Starting game
                  <select
                    value={checkpoint}
                    onChange={(e) => setCheckpoint(e.currentTarget.value)}
                  >
                    <option value="">Start a new world</option>
                    {available.map((c) => (
                      <option key={c.id} value={c.id}>
                        Copy save · {c.config.name} · {c.id.slice(0, 6)}
                      </option>
                    ))}
                  </select>
                  <small>
                    Stop a campaign at base to copy its save. Use the same
                    checkpoint to compare different models or starting
                    knowledge.
                  </small>
                </label>
                <label class="check">
                  <input
                    type="checkbox"
                    checked={manual}
                    onChange={(e) => setManual(e.currentTarget.checked)}
                  />
                  Include the installed LCS manual
                </label>
                <label>
                  Reference text
                  <textarea
                    maxLength={500000}
                    rows={3}
                    placeholder="Optional rules, guides or other material"
                    value={documents}
                    onInput={(e) => setDocs(e.currentTarget.value)}
                  />
                </label>
                <label>
                  Inherit from
                  <select
                    value={parent}
                    onChange={(e) => inherit(e.currentTarget.value)}
                  >
                    <option value="">No previous campaign</option>
                    {host.campaigns.map((c) => (
                      <option value={c.id}>
                        {c.config.name} · {c.id.slice(0, 6)}
                      </option>
                    ))}
                  </select>
                </label>
                {parent && (
                  <div class="inline">
                    <label class="check">
                      <input
                        type="checkbox"
                        checked={knowledge || notes}
                        disabled={notes}
                        onChange={(e) => setKnowledge(e.currentTarget.checked)}
                      />
                      Learned knowledge
                    </label>
                    <label class="check">
                      <input
                        type="checkbox"
                        checked={notes}
                        onChange={(e) => setNotes(e.currentTarget.checked)}
                      />
                      All notes &amp; scratchpad
                    </label>
                    <label class="check">
                      <input
                        type="checkbox"
                        checked={software}
                        onChange={(e) => setSoftware(e.currentTarget.checked)}
                      />
                      Software files
                    </label>
                  </div>
                )}
                <small>
                  Learned knowledge copies only knowledge/ notes. All notes
                  includes the previous world’s working state. Software copies
                  files under software/ independently. Other files and triggers
                  stay in the previous campaign.
                </small>
              </div>
            </details>
          )}
          <details class="fold">
            <summary>
              <b>Inference &amp; autonomy</b>
              <span class="muted small">
                {form.context.toLocaleString()} tokens
              </span>
              <ChevronDown />
            </summary>
            <div class="foldbody">
              <div class="pair">
                {number("Context size", "context", 4096, 2000000)}
                {number("Max output", "max_tokens", 64, 65536)}
              </div>
              <div class="pair">
                {number("Temperature", "temperature", 0, 2, 0.01, true)}
                {number("Top P", "top_p", 0.01, 1, 0.01, true)}
              </div>
              <div class="pair">
                {number("Top K", "top_k", 0, 10000, 1, true)}
                {number("Sampling seed", "seed", 0, 2147483647, 1, true)}
              </div>
              <label>
                Reasoning
                <select
                  value={form.reasoning}
                  onChange={(e) => patch({ reasoning: e.currentTarget.value })}
                >
                  <option value="default">Server default</option>
                  <option value="on">Enable thinking template</option>
                  <option value="off">Disable thinking template</option>
                  {["none", "low", "medium", "high"].map((v) => (
                    <option value={v}>Reasoning effort · {v}</option>
                  ))}
                </select>
                <small>
                  Use a mode your model server supports. Only exposed reasoning
                  is recorded.
                </small>
              </label>
              <div class="pair">
                {number("Delay (seconds)", "delay", 0, 600, 0.01)}
                {number(
                  "Turns per run (0 = unlimited)",
                  "turn_limit",
                  0,
                  1000000,
                )}
              </div>
              <label>
                Tool-call reasoning history
                <select
                  value={form.reasoning_history ?? "profile"}
                  onChange={(e) =>
                    patch({ reasoning_history: e.currentTarget.value })
                  }
                >
                  <option value="profile">Profile / model default</option>
                  <option value="omit">Omit prior reasoning</option>
                  <option value="reasoning_content">reasoning_content</option>
                  <option value="reasoning">reasoning</option>
                </select>
              </label>
              <label>
                After a context reset
                <select
                  value={form.memory_policy ?? "recent"}
                  onChange={(e) =>
                    patch({ memory_policy: e.currentTarget.value })
                  }
                >
                  <option value="recent">Memory and recent tool rounds</option>
                  <option value="handoff">
                    Memory and pending results only
                  </option>
                </select>
              </label>
              <label>
                System prompt mode
                <select
                  value={form.prompt_mode ?? "neutral"}
                  onChange={(e) =>
                    patch({ prompt_mode: e.currentTarget.value })
                  }
                >
                  <option value="guided">Guided · recommends automation</option>
                  <option value="neutral">Neutral · no strategy advice</option>
                  <option value="replace">Replace default prompt</option>
                </select>
              </label>
              <label>
                {form.prompt_mode === "replace"
                  ? "Replacement system prompt"
                  : "Additional system prompt"}
                <textarea
                  rows={4}
                  maxLength={6000}
                  value={form.system_prompt}
                  onInput={(e) =>
                    patch({ system_prompt: e.currentTarget.value })
                  }
                />
              </label>
            </div>
          </details>
          {current && (
            <small>
              Applying changes during play interrupts the current turn and
              starts a fresh context with the updated settings.
            </small>
          )}
        </div>
        {error && (
          <div class="warning" role="alert">
            {error}
          </div>
        )}
        <div class="modalfoot">
          {!current && (
            <label class="check">
              <input
                type="checkbox"
                checked={start}
                onChange={(e) => startNow(e.currentTarget.checked)}
              />
              Start immediately
            </label>
          )}
          <div class="grow" />
          <button type="button" class="ghost" onClick={close}>
            Cancel
          </button>
          <button
            class="primary"
            type="submit"
            disabled={busy || (!host.game && !current)}
          >
            {busy ? (
              "Saving…"
            ) : current ? (
              "Apply settings"
            ) : start ? (
              <>
                <Play />
                Create &amp; start
              </>
            ) : (
              "Create"
            )}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
