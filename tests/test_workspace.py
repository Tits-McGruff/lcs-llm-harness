"""The Docker integration uses real disposable volumes and the normal console API."""

import asyncio
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from lcs_harness import docker
from lcs_harness.agent import Agent
from lcs_harness.campaign import Registry
from lcs_harness.config import Experiment, NewCampaign, Settings, Workspace
from lcs_harness.context import Window
from lcs_harness.delivery import open_mail
from lcs_harness.memory import Memory, add_document
from lcs_harness.screen import Screen
from lcs_harness.session import Session
from lcs_harness.store import Store, encode
from lcs_harness.tools import TOOLS
from lcs_harness.workspace import Command, Shell, Trigger, trigger


def test_build_context_contains_only_the_package_and_runner(monkeypatch):
    def build(args, *, input, **kwargs):
        assert args[:3] == ["docker", "build", "--network=none"]
        with tarfile.open(mode="r:gz", fileobj=io.BytesIO(input)) as archive:
            assert archive.getnames() == list(docker.SOURCES)

    monkeypatch.setattr(subprocess, "run", build)
    docker.build(Workspace())
    assert {t["function"]["name"] for t in TOOLS} == {"play", "observe", "memory", "shell", "trigger", "compact"}
    cmd = docker.command(Workspace(), "name", "lcs-volume")
    for value in [
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=1024",
        "--pull=never",
        "--user=10001:10001",
    ]:
        assert value in cmd
    assert "4096m" in cmd and "1800s" in cmd and "--privileged" not in cmd
    assert "--cpus" not in cmd and "--ulimit" not in " ".join(cmd)
    assert "guard" not in TOOLS[0]["function"]["parameters"]["properties"]
    custom = docker.command(Workspace(memory_mib=8192, cpus=6, pids_limit=0, timeout=0), "custom", "data")
    assert "8192m" in custom and "0s" in custom and "--pids-limit=-1" in custom and "--cpus" in custom
    assert Workspace(timeout=86400).timeout == 86400
    assert cmd[cmd.index("--mount") + 1] == "type=volume,source=lcs-volume,target=/workspace"
    assert "bind" not in " ".join(cmd)


async def test_queued_results_get_space_beside_large_old_receipt(store: Store):
    config = Experiment(name="small", context=4096, max_tokens=1024, memory_policy="handoff")
    old = store.record("result", {"name": "shell", "tool": 1, "output": {"output": "A" * 30000}})
    frame = Screen(80, tuple("x" * 75 for _ in range(25)))
    for i in range(6):
        store.record(
            "result",
            {"name": "play", "tool": 2, "output": {"interrupted": f"new observation {i}", "final": frame.describe()}},
        )
        start = dict((e["id"], o) for e, o in open_mail(store))[old]
        w = Window(store)
        w.rebuild(config, frame, "server overflow", small=True)
        assert f"new observation {i}" in encode(w.messages)
        assert w.delivery.pages[str(old)] > start
        assert w.size() <= config.context - config.max_tokens
        store.record("ack", {}, state={"delivery": w.delivery.state()})


async def test_closed_api_and_guarded_keys(session: Session):
    stop = asyncio.Event()
    j = Command(session, stop, "python test.py")
    first = await j.call("grid", {})
    assert first["id"] == session.frame_id and not first.get("title")
    response = await j.call("play", {"keys": ["abc"], "inspect": [2], "after": "key=c"})
    assert response["text"].splitlines()[1] == "key=c"
    assert "key=b" in response["inspected"][0]["screen"]
    assert "A - Ada" in (await j.call("grid", {"at": first["id"]}))["lines"]
    with pytest.raises(ValueError, match="screen"):
        await j.call("grid", {"at": j.seq})
    assert len(await j.call("history", {"query": "Ada"})) == 1
    missed = await j.call("play", {"keys": ["z"], "guard": "absent"})
    assert "Guard" in missed["interrupted"] and missed["sent"] == 0
    assert (await j.call("play", {"keys": ["u"]}))["sent"] == 1
    with pytest.raises(ValueError):
        await j.call("control", {"action": "stop"})
    assert j.sent == 4 and session.store.stats["keys"] == 4
    assert (session.store.latest("batch") or {})["body"]["command"] == j.seq
    for name in ("../root", "/private", "x/../y", "x\0f"):
        with pytest.raises(ValueError):
            j.file({"name": name, "value": {"size": 1, "text": "a", "executable": False}})
    with pytest.raises(ValueError):
        j.file({"name": "a", "value": {"size": 1, "text": "xx", "executable": False}})


async def test_python_history_is_independent_of_model_pages(session: Session):
    for i in range(65):
        session.record(Screen(30, (f"Sample {i}",)), "agent")
    cmd = Command(session, asyncio.Event(), "python")
    rows = await cmd.call("history", {"query": "Sample", "limit": 60})
    assert len(rows) == 60 and rows[0]["text"] == "Sample 64"
    window = await cmd.call("history", {"after": rows[50]["id"], "before": rows[0]["id"], "limit": None})
    assert window == rows[1:50]
    assert len(Memory(action="history", kind="screen", query="Sample").run(session.store)["matches"]) == 12


async def test_trigger_consumes_before_dispatch_and_stops_on_failure(session: Session, settings: Settings, monkeypatch):
    agent = Agent(session, settings.profile("llama.cpp"))
    Trigger(action="set", name="survey", command="python run.py", when="roster", times=3).apply(session)
    assert trigger(session) is None
    await session.press("a", "agent")
    count = 0

    async def invoke(spec, game, stop):
        nonlocal count
        count += 1
        assert game.store.get("triggers")["survey"]["remaining"] == 3 - count
        assert not trigger(game)
        return {"exit_code": count - 1}

    monkeypatch.setattr(Shell, "invoke", invoke)
    await agent.fire()
    await agent.fire()
    assert count == 1
    await session.press("a", "agent")
    await agent.fire()
    assert count == 1
    await session.press("b", "agent")
    await agent.fire()
    assert count == 2 and not session.store.get("triggers")
    assert len(open_mail(session.store)) == 2
    assert "trigger" in encode(session.store.latest("result"))


def test_only_intended_history_reaches_player(store: Store):
    store.record("backend", {"settings": {"internal": "EXCLUDED"}})
    for kind in ("", "backend"):
        assert Memory(action="history", kind=kind, query="EXCLUDED").run(store) == {"matches": [], "older_than": None}
    store.put("note", "public", "needle")
    for _ in range(20):
        store.record("backend", {"settings": {"internal": "needle"}})
    hits = Memory(action="history", query="needle").run(store)
    assert [m["kind"] for m in hits["matches"]] == ["note"]
    add_document(store, "guide", "Provided material")
    assert Memory(action="read", name="docs/guide/001").run(store)["text"] == "Provided material"


async def test_inheritance_is_a_snapshot_without_world_data(settings: Settings):
    r = Registry(settings)
    try:
        a = r.create(NewCampaign(config=Experiment(name="A"), manual=True))
        for name in ("software/report.py", "ledger.json", "software-other/old.py"):
            a.store.put("file", name, {"text": "old", "size": 3, "executable": False})
        a.store.put("note", "knowledge/one", "lesson")
        a.store.put("note", "scratchpad", "yesterday")
        Trigger(action="set", name="hook", command="date", when="Roster").apply(a.game)
        b = r.create(NewCampaign(config=Experiment(name="B"), inherit_from=a.id, inherit_software=True))
        a.store.put("file", "software/report.py", {"text": "new"})
        assert [v["name"] for v in b.store.items()] == ["software/report.py"]
        assert not b.store.get("triggers")
        assert b.store.item("file", "software/report.py")["text"] == "old"
        w = Window(b.store)
        w.rebuild(b.store.config, Screen(80, ("live",)), "automatic")
        assert a.id in encode(w.messages) and "software/report.py" in encode(w.messages)
        assert "yesterday" not in encode(w.messages)
    finally:
        await r.close()


@pytest.mark.skipif(os.getenv("LCS_TEST_DOCKER") != "1", reason="Requires a prepared Linux Docker image")
async def test_real_container_restarts_errors_controls_and_inheritance(session: Session, settings: Settings):
    cfg = Settings.load(Path("harness.local.toml")).workspace
    assert await docker.inspect(cfg)
    session.workspace = cfg
    stop = asyncio.Event()
    settings.workspace = cfg
    r = Registry(settings)
    volumes = set()
    try:
        first = await Shell(
            command="""set -e
test "$(id -u)" = 10001
test "$(ls /sys/class/net)" = lo
test ! -e /var/run/docker.sock
test ! -e /mnt/c
test ! -e /game
test ! -e /history.sqlite3
test ! -w /opt
test ! -w /usr/local
grep -q '^NoNewPrivs:[[:space:]]*1' /proc/self/status
grep -q '^CapEff:[[:space:]]*0000000000000000' /proc/self/status
test "$(ulimit -f)" = unlimited
cat /sys/fs/cgroup/memory.max
cat > software/demo.py <<'PY'
from lcs import screen, play, grid, history, memory
def action():
    before=grid()
    assert 'A - Ada' in screen()
    assert 'key=b' in play(['a','b'],guard='Roster')
    assert 'key=a' in history('key=a')[0]['text']
    assert 'A - Ada' in screen(before['id'])
    assert not memory('list',query='docs/')['count']
    return 'done'
PY
echo private > state
python -c 'from demo import action; print(action())'
python - <<'PY'
import subprocess,sys
p=subprocess.run([sys.executable, "-c", "from lcs import screen; print(screen())"],capture_output=True,text=True)
assert p.returncode == 0 and "key=b" in p.stdout, p.stderr
PY
"""
        ).invoke(session, stop)
        volumes.add(session.store.get("volume"))
        assert first.get("exit_code") == 0, first["output"]
        assert first["sent"] == 2 and "done" in first["output"]
        assert str(cfg.memory_mib * 1048576) in first["output"]
        assert 0 < first["peak_bytes"] < cfg.memory_mib * 1048576
        db = session.store
        db.close()
        db = Store(db.directory)
        session.store = db
        second = await Shell(command="cat state; python -c 'import demo; 1/0'").invoke(session, stop)
        assert second["exit_code"] == 1 and "ZeroDivisionError" in second["output"] and "private" in second["output"]
        a = r.create(NewCampaign(config=Experiment(name="parent")))
        a.game.record(Screen(80, ("live",)), "launch")
        generated = await Shell(
            command="""set -e
mkdir -p software/pkg/empty
echo 'from pkg.module import demo' > software/pkg/__init__.py
echo 'def demo(): return 42' > software/pkg/module.py
echo private > state
python - <<'PY'
from pathlib import Path
import sqlite3
with sqlite3.connect("software/pkg/data.db") as db:
    db.execute("create table t as select zeroblob(18*1024*1024) payload")
for i in range(520):
    Path(f'software/pkg/{i}.txt').write_text(str(i)*4096)
print('x'*150000+'TAIL')
PY"""
        ).invoke(a.game, stop)
        volumes.add(a.store.get("volume"))
        assert generated["exit_code"] == 0 and not generated.get("snapshot_warning")
        assert len(a.store.items()) > 520 and len(generated["output"]) < 8000 and "output_file" in generated
        assert a.store.item("file", "software/pkg/data.db")["size"] > 16 * 1024 * 1024
        child = r.create(NewCampaign(config=Experiment(name="child"), inherit_software=True, inherit_from=a.id))
        volumes.add(child.store.get("volume"))
        changed = await Shell(
            command=f"echo changed > software/pkg/module.py; tail -c 5 {generated['output_file']}"
        ).invoke(a.game, stop)
        assert changed["output"].strip() == "TAIL" and len(changed["file_events"]) == 1
        child.game.record(Screen(80, ("live",)), "launch")
        result = await Shell(
            command="""set -e
test ! -e state && test ! -e /parent && test -d software/pkg/empty
python - <<'PY'
import sqlite3, pkg
assert pkg.demo()==42
assert open('software/pkg/519.txt').read() == '519'*4096
assert sqlite3.connect('software/pkg/data.db').execute('select length(payload) from t').fetchone()[0] == 18*1024*1024
PY"""
        ).invoke(child.game, stop)
        assert len(volumes) == 3 and result["exit_code"] == 0, result
        session.workspace = cfg.model_copy(update={"timeout": 0})
        recovered = await Shell(
            command="""python - <<'PY'
import lcs
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
for condition, sent in [({"guard":"absent"},0),({"checks":[{"at":1,"expect":"absent"}]},1),({"stop_on":["Roster"]},1)]:
    try: lcs.play("xy",**condition)
    except lcs.PlayInterrupted as exc: assert exc.result["sent"] == sent and exc.result["text"] == lcs.screen()
    else: raise AssertionError(condition)
    assert "key=z" in lcs.play("z")
result=lcs.play("y"*129,after="absent",details=True)
assert result["sent"]==129 and result["mismatch"]
screens=lcs.history(limit=60)
assert len(screens)==60 and lcs.history(before=screens[0]['id'],after=screens[-1]['id'],limit=None)==screens[1:-1]
with ProcessPoolExecutor(3, mp_context=multiprocessing.get_context('fork')) as pool:
    assert all('key=y' in s for s in pool.map(lcs.screen,[None]*260))
PY"""
        ).invoke(session, stop)
        assert recovered["exit_code"] == 0 and recovered["sent"] == 134 and recovered["game_calls"] > 256, recovered
        pause = asyncio.create_task(Shell(command="sleep 30; touch late").invoke(session, stop))
        await asyncio.sleep(2)
        stop.set()
        assert "interrupted" in await asyncio.wait_for(pause, 10)
        final = await Shell(command="test ! -e late && cat state").invoke(session, asyncio.Event())
        assert "private" in final["output"] and final["exit_code"] == 0
        session.workspace = cfg.model_copy(update={"timeout": 1})
        timed = await Shell(command="sleep 8").invoke(session, asyncio.Event())
        assert "time limit" in timed["interrupted"] and timed["exit_code"] == 124
        # Simulate pointing the journal at the wrong daemon. Never create a replacement.
        import uuid

        absent = "lcs-work-" + uuid.uuid4().hex
        db.record("workspace", {}, state={"volume": absent})
        check = await Shell(command="echo started").invoke(session, asyncio.Event())
        assert "volume unavailable" in check["interrupted"] and "started" not in check["output"]
        assert db.item("file", "state")["text"] == "private\n"
    finally:
        await r.close()
        for name in volumes:
            if name and name.startswith("lcs-work-"):
                subprocess.run([*cfg.docker(), "volume", "rm", name], check=True, timeout=20)


async def test_failed_shell_stops_planned_input(session: Session, settings: Settings, monkeypatch):
    agent = Agent(session, settings.profile("llama.cpp"))

    async def invoke(spec, game, stop):
        return {"exit_code": 1, "output": "NameError"}

    monkeypatch.setattr(Shell, "invoke", invoke)
    await agent.act(
        {
            "calls": [
                {"id": "a", "name": "shell", "arguments": encode({"command": "python bad.py"})},
                {"id": "b", "name": "play", "arguments": encode({"keys": ["a"]})},
            ],
            "finish": "tool_calls",
            "content": "",
        }
    )
    assert not session.store.latest("input")
    assert "Shell exited" in (session.store.latest("result") or {})["body"]["output"]["skipped"]
