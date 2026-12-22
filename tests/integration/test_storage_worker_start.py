"""Exercise the SQLite bootstrap boundary through a real governed retrieval."""

import asyncio
import gc
import json
import selectors
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from time import monotonic

import pytest
from aiosqlite import core
from sqlalchemy import URL, event

from eaief.adapters.storage import sqlite
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import EAIEFError, PolicyDenied, StorageWorkerUnavailable
from eaief.model import RetrievalPlan, RetrievalResult
from eaief.ports import transaction
from eaief.services.policy import enforcement
from tests.acceptance.test_retrieval_findings import plan_for
from tests.integration.test_retrieval_publication import collection

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("database", ["sqlite"], indirect=True)
@pytest.mark.parametrize("loss", ["reader", "writer", "normal"])
async def test_worker_start(database, monkeypatch, request, loss, caplog):
    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",))
    before = await world.chain()
    engine = database.store.engine
    await engine.dispose()  # Force a physical open on the reader.
    threads, entered, errors, admissions = [], [], [], []
    injected = RuntimeError(
        "Cannot install a trace function while another trace function is being installed"
    )
    connect = core.Connection.__await__
    target = core._connection_worker_thread
    install = sys.settrace
    previous = sys.unraisablehook

    def observe(proxy):
        threads.append(proxy._thread)
        return connect(proxy)

    def run(*args):
        entered.append(threading.current_thread())
        target(*args)

    inject = loss == "reader"

    @asynccontextmanager
    async def open_for_enforcement(store, context, write=True):
        nonlocal inject
        if write and loss == "writer":
            # Discard the reader's pooled connection. Lose a fresh worker at audit open.
            await engine.dispose()
            inject = True
        async with transaction(store, context, write) as unit:
            yield unit

    def trace(hook):
        if inject and hook is threading.gettrace() and threading.current_thread() in threads:
            raise injected
        install(hook)

    def capture(details):
        if details.exc_value is injected:
            errors.append(str(details.exc_value))
        else:
            previous(details)

    def admit(*args):
        admissions.append(True)

    event.listen(engine.sync_engine, "connect", admit)
    initial = asyncio.all_tasks()
    problem, results = None, ()
    start = monotonic()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(enforcement, "transaction", open_for_enforcement)
            patch.setattr(core.Connection, "__await__", observe)
            patch.setattr(core, "_connection_worker_thread", run)
            patch.setattr(sys, "unraisablehook", capture)
            if threading.gettrace() is None:
                patch.setattr(threading, "_trace_hook", lambda *_: None)
            patch.setattr(sys, "settrace", trace)
            try:
                results = await retrieval.execute(world.request(), plan)
            except EAIEFError as error:
                problem = error
    finally:
        event.remove(engine.sync_engine, "connect", admit)
    elapsed = monotonic() - start
    failures = [
        json.loads(record.getMessage())["attributes"]
        for record in caplog.records
        if record.name == "eaief.telemetry"
        and "eaief.policy.enforcement.failure" in record.getMessage()
    ]
    raw = dict(
        failures=[(signal["phase"], signal["exception_type"]) for signal in failures],
        starts=len(threads),
        targets=len(entered),
        bootstrap=errors,
        admissions=len(admissions),
        pending=len(asyncio.all_tasks() - initial),
    )
    async with transaction(database.store, world.ctx, False) as unit:
        counts = [
            await (await unit.repository(model)).count()
            for model in (RetrievalPlan, RetrievalResult)
        ]
    delivered = dict(
        problem=problem.problem_details() if problem else None,
        outcomes=[r.outcome for r in results],
        persisted=counts,
        audits=await world.chain() - before,
        seconds=elapsed,
    )
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    if loss != "normal":
        readers = int(loss == "writer")
        assert raw == dict(
            failures=[(loss, "StorageWorkerUnavailable")],
            starts=readers + 1,
            targets=readers,
            bootstrap=[str(injected)],
            admissions=readers,
            pending=0,
        )
        assert not threads[-1].is_alive()
        assert not results and counts == [0, 0] and delivered["audits"] == 0
        assert elapsed < 2, delivered
        if loss == "writer":
            assert isinstance(problem, PolicyDenied), delivered
            assert problem.decision
            assert delivered["problem"] == {
                "type": "urn:eaief:problem:policy-denied",
                "title": "Access denied",
                "status": 403,
                "detail": "The action is not authorised.",
                "decision": problem.decision,
            }
        else:
            assert isinstance(problem, StorageWorkerUnavailable), delivered
            assert problem.__cause__ is problem.__context__ is None
            # The entire public body is fixed. No decision, thread name or path.
            assert delivered["problem"] == {
                "type": "urn:eaief:problem:storage-worker-unavailable",
                "title": "Storage worker unavailable",
                "status": 503,
                "detail": "The storage worker could not start.",
            }
    else:
        assert raw == dict(failures=[], starts=1, targets=1, bootstrap=[], admissions=1, pending=0)
        assert problem is None and counts == [1, 1] and delivered["audits"] == 1
        assert [row.object_ref for row in results] == [entry.revision_ref]


async def test_same_engine_orders_bootstrap_but_allows_concurrent_opens(tmp_path, monkeypatch):
    loop = asyncio.get_running_loop()
    starting, contending = asyncio.Event(), asyncio.Event()
    resume = threading.Event()
    overlap = threading.Barrier(2, timeout=5)
    threads, turns = [], []
    original = sqlite.connect
    connect = core.Connection.__await__
    install = sys.settrace

    def observe(proxy):
        threads.append(proxy._thread)
        return connect(proxy)

    def enter(turn, *args):
        turns.append(turn)
        if len(turns) == 2:
            loop.call_soon(contending.set)
        return original(turn, *args)

    def trace(hook):
        if threads and threading.current_thread() is threads[0] and hook is threading.gettrace():
            loop.call_soon_threadsafe(starting.set)
            assert resume.wait(10)
        install(hook)

    class Concurrent(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            overlap.wait()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(sqlite, "connect", enter)
    monkeypatch.setattr(core.Connection, "__await__", observe)
    monkeypatch.setattr(sqlite3, "Connection", Concurrent)
    if threading.gettrace() is None:
        monkeypatch.setattr(threading, "_trace_hook", lambda *_: None)
    monkeypatch.setattr(sys, "settrace", trace)
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "library.sqlite")))

    async def query():
        async with engine.connect() as db:
            return (await db.exec_driver_sql("SELECT 1")).scalar_one()

    tasks = [asyncio.create_task(query())]
    try:
        await asyncio.wait_for(starting.wait(), timeout=5)
        tasks.append(asyncio.create_task(query()))
        await asyncio.wait_for(contending.wait(), timeout=5)
        assert turns[0] is turns[1] is sqlite.START_TURN and turns[0].waiting == 1
        assert len(threads) == 1
        resume.set()
        assert await asyncio.gather(*tasks) == [1, 1]
        assert len(threads) == 2
    finally:
        resume.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()


async def test_expired_bootstrap_turn_never_starts_a_worker(tmp_path, monkeypatch):
    # Hold a private start turn while an independent request expires.
    startup = sqlite.StartTurn()
    connect = sqlite.connect

    def use_held_turn(_startup, *args):
        return connect(startup, *args)

    monkeypatch.setattr(sqlite, "connect", use_held_turn)
    path = tmp_path / "private.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(path)), timeout_ms=500)

    async def query():
        async with engine.connect() as db:
            return (await db.exec_driver_sql("SELECT 1")).scalar_one()

    try:
        async with holding(startup):
            with pytest.raises(TimeoutError, match="The SQLite connection open timed out"):
                await asyncio.create_task(query())
            assert not path.exists() and startup.waiting == 0
        assert await query() == 1
    finally:
        await engine.dispose()


@asynccontextmanager
async def holding(turn):
    token = await turn.acquire(asyncio.get_running_loop().time() + 30)
    try:
        yield token
    finally:
        turn.release(token)


def observe_turn(tmp_path, monkeypatch):
    """Capture the actual turn without replacing it or binding it to this loop."""
    connect = sqlite.connect
    turns = []

    def observe(turn, *args):
        turns.append(turn)
        return connect(turn, *args)

    monkeypatch.setattr(sqlite, "connect", observe)
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "turn.sqlite")))
    return engine, turns


async def read_one(engine):
    async with engine.connect() as db:
        return (await db.exec_driver_sql("SELECT 1")).scalar_one()


def test_one_engine_contends_in_two_successive_event_loops(tmp_path, monkeypatch):
    engine, turns = observe_turn(tmp_path, monkeypatch)

    async def contend():
        try:
            assert await read_one(engine) == 1
            await engine.dispose()
            turn = turns[0]
            async with holding(turn):
                pending = asyncio.create_task(read_one(engine))
                await asyncio.sleep(0)  # Let the physical open queue behind this owner.
                assert turns[-1] is turn and turn.waiting == 1
            assert await pending == 1
        finally:
            await engine.dispose()

    asyncio.run(contend())
    asyncio.run(contend())
    assert len(turns) == 4 and all(turn is sqlite.START_TURN for turn in turns)
    assert not sqlite.START_TURN.held and sqlite.START_TURN.waiting == 0


async def test_cancelled_waiter_leaves_next_open_intact(tmp_path, monkeypatch):
    engine, turns = observe_turn(tmp_path, monkeypatch)
    try:
        assert await read_one(engine) == 1
        await engine.dispose()
        turn = turns[0]
        async with holding(turn):
            cancelled = asyncio.create_task(read_one(engine))
            following = asyncio.create_task(read_one(engine))
            await asyncio.sleep(0)
            assert turn.waiting == 2
            cancelled.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled
            assert turn.waiting == 1
        assert await following == 1
        assert turn.waiting == 0 and not turn.held
        assert len(turns) == 3 and all(seen is sqlite.START_TURN for seen in turns)
    finally:
        await engine.dispose()


BOOTSTRAP_ERROR = "Cannot install a trace function while another trace function is being installed"


@pytest.mark.parametrize("schedule", ["overlap", "sequential", "claim-lapsed"])
async def test_workers_of_two_engines_never_install_tracing_together(
    tmp_path, monkeypatch, request, schedule
):
    # CPython 3.11 keeps one process-wide flag while it installs a trace function and
    # refuses a second installer. The stand-in below raises that error for a worker that
    # would overlap the installation of another worker. The first worker stays inside
    # its installation while the second engine opens. In "claim-lapsed" the turn's clock
    # passes the first holder's deadline in that state, the one overlap the turn allows.
    loop = asyncio.get_running_loop()
    installing_first = asyncio.Event()
    resume = threading.Event()
    guard = threading.Lock()
    installing, overlaps, threads, entered, bootstrap = [], [], [], [], []
    connect = core.Connection.__await__
    target = core._connection_worker_thread
    install = sys.settrace
    previous = sys.unraisablehook

    def observe(proxy):
        threads.append(proxy._thread)
        return connect(proxy)

    def run(*args):
        entered.append(threading.current_thread())
        target(*args)

    def trace(hook):
        thread = threading.current_thread()
        if hook is not threading.gettrace() or thread not in threads:
            return install(hook)
        with guard:
            if installing:
                overlaps.append(threads.index(thread))
                raise RuntimeError(BOOTSTRAP_ERROR)
            installing.append(thread)
        try:
            if schedule != "sequential" and thread is threads[0]:
                loop.call_soon_threadsafe(installing_first.set)
                assert resume.wait(10)
            return install(hook)
        finally:
            with guard:
                installing.remove(thread)

    def capture(details):
        if str(details.exc_value) == BOOTSTRAP_ERROR:
            bootstrap.append(str(details.exc_value))
        else:
            previous(details)

    monkeypatch.setattr(core.Connection, "__await__", observe)
    monkeypatch.setattr(core, "_connection_worker_thread", run)
    monkeypatch.setattr(sys, "unraisablehook", capture)
    if threading.gettrace() is None:
        monkeypatch.setattr(threading, "_trace_hook", lambda *_: None)
    monkeypatch.setattr(sys, "settrace", trace)
    engines = [
        database_engine(
            URL.create("sqlite", database=str(tmp_path / f"engine-{index}.sqlite")),
            timeout_ms=30_000,
        )
        for index in range(2)
    ]
    tasks, started_while_first_installs = [asyncio.create_task(read_one(engines[0]))], None
    try:
        if schedule == "overlap":
            await asyncio.wait_for(installing_first.wait(), timeout=5)
            tasks.append(asyncio.create_task(read_one(engines[1])))
            # Give the second open time to start its worker if nothing orders it.
            await asyncio.wait((tasks[1],), timeout=0.5)
            started_while_first_installs = len(threads)
            resume.set()
        elif schedule == "claim-lapsed":
            await asyncio.wait_for(installing_first.wait(), timeout=5)
            monkeypatch.setattr(sqlite, "monotonic", lambda: monotonic() + 31)
            tasks.append(asyncio.create_task(read_one(engines[1])))
            await asyncio.wait((tasks[1],), timeout=9)
            started_while_first_installs = len(threads)
            resume.set()
        else:
            await tasks[0]
            tasks.append(asyncio.create_task(read_one(engines[1])))
        results = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        resume.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        for engine in engines:
            await engine.dispose()
    raw = dict(
        starts=len(threads),
        targets=len(entered),
        overlapping_installs=overlaps,
        bootstrap=bootstrap,
        started_while_first_installs=started_while_first_installs,
    )
    delivered = [r if isinstance(r, int) else type(r).__name__ for r in results]
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    if schedule == "claim-lapsed":
        # The late worker is lost and typed. test_worker_start maps it to 503 and 403.
        assert delivered == [1, "StorageWorkerUnavailable"], raw
        assert raw == dict(
            starts=2,
            targets=1,
            overlapping_installs=[1],
            bootstrap=[BOOTSTRAP_ERROR],
            started_while_first_installs=2,
        )
        return
    assert delivered == [1, 1], raw
    assert raw == dict(
        starts=2,
        targets=2,
        overlapping_installs=[],
        bootstrap=[],
        started_while_first_installs=1 if schedule == "overlap" else None,
    )


async def queue_behind(turn):
    while turn.waiting == 0:
        await asyncio.sleep(0.001)


def test_turn_passes_to_a_caller_queued_on_another_thread_and_loop(tmp_path):
    turn = sqlite.START_TURN
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "threads.sqlite")))
    held, queued = threading.Event(), threading.Event()
    failures = []

    async def hold():
        async with holding(turn):
            held.set()
            # Release only once the other thread's open waits behind this holder.
            assert await asyncio.to_thread(queued.wait, 10)

    def owner():
        try:
            asyncio.run(hold())
        except BaseException as error:  # Reported to the test thread below.
            failures.append(error)
            held.set()

    async def contend():
        pending = asyncio.create_task(read_one(engine))
        try:
            await asyncio.wait_for(queue_behind(turn), timeout=5)
            queued.set()
            return await pending
        finally:
            await engine.dispose()

    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert held.wait(10) and not failures
        assert asyncio.run(contend()) == 1
    finally:
        queued.set()
        thread.join(10)
    assert not failures and not thread.is_alive()
    assert not turn.held and turn.waiting == 0


class TurnClock:
    """A controlled clock for the turn and its loops. Idle loops advance it to their next timer."""

    def __init__(self, monkeypatch):
        self.now = 0.0
        self.loops = []
        monkeypatch.setattr(sqlite, "monotonic", lambda: self.now)

    def loop(self):
        clock = self

        class Selector(selectors.DefaultSelector):
            def select(self, timeout=None):
                ready = super().select(0)
                if not ready:
                    assert timeout is not None, "Nothing can wake this loop."
                    clock.now += timeout
                return ready

        class Loop(asyncio.SelectorEventLoop):
            def time(self):
                return clock.now

        loop = Loop(Selector())
        self.loops.append(loop)
        return loop

    def queue(self, turn, loop, open_by):
        """Queue one caller on its loop, then leave that loop stopped."""

        async def attempt():
            try:
                token = await turn.acquire(open_by)
            except TimeoutError:
                return "TimeoutError", self.now
            turn.release(token)
            return "turn", self.now

        waiting = turn.waiting
        task = loop.create_task(attempt())
        loop.run_until_complete(asyncio.sleep(0))
        assert turn.waiting == waiting + 1, "The caller did not queue."
        return task

    def close(self):
        for loop in self.loops:
            if not loop.is_closed():
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.wait(pending))
                loop.close()


@pytest.fixture
def clock(monkeypatch):
    clock = TurnClock(monkeypatch)
    yield clock
    clock.close()


@pytest.mark.parametrize(
    ("holder", "served_at"), [("stalled", 2.0), ("running", 0.5)], ids=["stalled", "running"]
)
def test_waiter_gets_the_turn_at_a_stalled_holders_deadline(clock, holder, served_at):
    turn = sqlite.StartTurn()
    owner, caller = clock.loop(), clock.loop()
    token = owner.run_until_complete(turn.acquire(2.0))  # This loop does not run again.
    waiter = clock.queue(turn, caller, 16.0)
    assert turn.held and turn.waiting == 1 and clock.now == 0.0
    if holder == "running":
        caller.call_later(0.5, turn.release, token)
    assert caller.run_until_complete(waiter) == ("turn", served_at)
    assert not turn.held and turn.waiting == 0
    turn.release(token)  # A late release from the stalled holder changes nothing.
    assert not turn.held


def test_expired_waiter_is_skipped_when_the_holders_claim_lapses(clock):
    turn = sqlite.StartTurn()
    owner, stalling, caller = clock.loop(), clock.loop(), clock.loop()
    owner.run_until_complete(turn.acquire(1.0))
    expired = clock.queue(turn, stalling, 0.5)
    live = clock.queue(turn, caller, 3.0)
    assert turn.waiting == 2 and clock.now == 0.0

    # Neither the holder nor the first waiter runs as their deadlines pass.
    assert caller.run_until_complete(live) == ("turn", 1.0)
    assert not turn.held and turn.waiting == 0
    assert stalling.run_until_complete(expired) == ("TimeoutError", 1.0)


@pytest.mark.parametrize(
    ("loop_state", "served_at"),
    [("stopped", 2.0), ("closed", 2.0), ("closed-before-grant", 1.0), ("running", 1.0)],
)
def test_turn_granted_to_a_loop_that_never_resumes_moves_on(clock, loop_state, served_at):
    # The first holder's deadline is the latest of all. Only the granted waiter's own
    # deadline can end its claim, so the next waiter must watch the queue ahead of it.
    turn = sqlite.StartTurn()
    first, stalling, caller = clock.loop(), clock.loop(), clock.loop()
    token = first.run_until_complete(turn.acquire(64.0))
    granted = clock.queue(turn, stalling, 2.0)
    waiter = clock.queue(turn, caller, 32.0)
    assert turn.waiting == 2 and clock.now == 0.0

    def hand_over():
        if loop_state == "closed-before-grant":
            stalling.close()
        turn.release(token)
        if loop_state == "closed":
            stalling.close()
        if loop_state == "running":
            stalling.run_until_complete(granted)

    # A running loop cannot run another one, so bring the clock to the hand-over first.
    caller.run_until_complete(asyncio.sleep(1.0))
    hand_over()
    assert caller.run_until_complete(waiter) == ("turn", served_at)
    assert not turn.held and turn.waiting == 0
    if loop_state == "stopped":
        # The stalled caller resumes after its claim lapsed and gets no turn.
        assert stalling.run_until_complete(granted) == ("TimeoutError", served_at)
    if stalling.is_closed():
        granted._log_destroy_pending = False  # Its loop is gone, so it stays pending.


@pytest.mark.parametrize("holder", ["stalled", "running"])
def test_open_behind_a_stalled_holder_is_delivered(tmp_path, request, holder):
    # Real clocks and a real worker. The caller has ten seconds left after the stalled
    # holder's one-second deadline, and the delivered result shows which one it met.
    turn = sqlite.START_TURN
    engine = database_engine(
        URL.create("sqlite", database=str(tmp_path / "stalled.sqlite")), timeout_ms=11_000
    )
    owner = asyncio.new_event_loop()
    lease = 1.0 if holder == "stalled" else 30.0
    raw = {}

    async def contend():
        pending = asyncio.create_task(read_one(engine))
        try:
            if holder == "running":
                await asyncio.wait_for(queue_behind(turn), timeout=5)
                raw["queued"] = turn.waiting
                turn.release(token)
            return await pending
        except TimeoutError as error:
            return type(error).__name__
        finally:
            await engine.dispose()

    start = monotonic()
    token = owner.run_until_complete(turn.acquire(owner.time() + lease))
    try:
        delivered = asyncio.run(contend())
        raw["seconds"] = monotonic() - start
    finally:
        turn.release(token)
        owner.close()
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    assert delivered == 1, raw
    # Not before the deadline of a stalled holder, and before that of a running one.
    assert raw["seconds"] >= lease if holder == "stalled" else raw["seconds"] < lease
    assert not turn.held and turn.waiting == 0


@pytest.mark.parametrize("claim", ["lapsed", "current"])
def test_holder_that_resumes_after_its_claim_lapsed_starts_no_worker(
    tmp_path, monkeypatch, request, claim
):
    # Stop the holder's loop between its admission and the first step of its physical
    # open. Shift the turn's clock past every deadline while the loop is stopped.
    turn = sqlite.START_TURN
    paths = [tmp_path / name for name in ("holder.sqlite", "next.sqlite")]
    engines = [
        database_engine(URL.create("sqlite", database=str(path)), timeout_ms=30_000)
        for path in paths
    ]
    starts = []
    connect = core.Connection.__await__
    wait = sqlite._OpenFile.wait_for_bootstrap
    owner = asyncio.new_event_loop()
    skipped = 0.0
    monkeypatch.setattr(sqlite, "monotonic", lambda: monotonic() + skipped)

    def observe(proxy):
        starts.append(proxy._thread)
        return connect(proxy)

    async def stop_first(self, physical):
        if self.loop is owner:
            owner.stop()
        await wait(self, physical)

    async def follow():
        try:
            return await read_one(engines[1])
        finally:
            await engines[1].dispose()

    monkeypatch.setattr(core.Connection, "__await__", observe)
    monkeypatch.setattr(sqlite._OpenFile, "wait_for_bootstrap", stop_first)
    raw, delivered = {}, {}
    task = owner.create_task(read_one(engines[0]))
    try:
        owner.run_forever()
        assert turn.held and not starts and not task.done()
        if claim == "lapsed":
            skipped = 31.0
            delivered["next"] = asyncio.run(follow())
        raw["started_while_stopped"] = len(starts)
        try:
            delivered["holder"] = owner.run_until_complete(task)
        except TimeoutError as error:
            delivered["holder"] = str(error)
        raw["started_after_resume"] = len(starts) - raw["started_while_stopped"]
        raw["holder_file"] = paths[0].exists()
    finally:
        if not task.done():
            task.cancel()
            owner.run_until_complete(asyncio.gather(task, return_exceptions=True))
        owner.run_until_complete(engines[0].dispose())
        owner.run_until_complete(owner.shutdown_default_executor())
        owner.close()
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    if claim == "lapsed":
        assert raw == dict(started_while_stopped=1, started_after_resume=0, holder_file=False)
        assert delivered == dict(next=1, holder="The SQLite connection open timed out.")
    else:
        assert raw == dict(started_while_stopped=0, started_after_resume=1, holder_file=True)
        assert delivered == dict(holder=1)
    assert not turn.held and turn.waiting == 0


@pytest.mark.parametrize("end", ["cancelled", "expired", "resumed"])
def test_waiter_that_stops_waiting_gives_back_its_grant(clock, end):
    # The grant reaches the waiter's loop while that loop does not run. The waiter then
    # ends without a turn, and its claim must end with it, before its deadline or a caller
    # comes.
    turn = sqlite.StartTurn()
    owner, caller = clock.loop(), clock.loop()
    token = owner.run_until_complete(turn.acquire(64.0))
    waiter = clock.queue(turn, caller, 2.0)
    turn.release(token)
    assert turn.held and turn.waiting == 0
    if end == "cancelled":
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            caller.run_until_complete(waiter)
    else:
        if end == "expired":
            clock.now = 2.0
        result = "TimeoutError" if end == "expired" else "turn"
        assert caller.run_until_complete(waiter) == (result, clock.now)
    assert not turn.held and turn.waiting == 0


def test_stale_release_leaves_the_turn_with_its_holder(clock):
    turn = sqlite.StartTurn()
    loop = clock.loop()
    first = loop.run_until_complete(turn.acquire(8.0))
    turn.release(first)
    second = loop.run_until_complete(turn.acquire(8.0))
    waiter = clock.queue(turn, loop, 8.0)
    turn.release(first)  # This claim has already ended.
    assert turn.holds(second) and turn.waiting == 1
    turn.release(second)
    assert loop.run_until_complete(waiter) == ("turn", 0.0)
    assert not turn.held


def bounded(turn, action):
    """Run the action on another thread. Free it and fail if it waits for its own lock."""
    failures = []

    def run():
        try:
            action()
        except BaseException as error:  # Reported to the test thread below.
            failures.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(5)
    stuck = thread.is_alive()
    while thread.is_alive():
        if turn._lock.locked():
            turn._lock.release()
        thread.join(0.05)
    assert not stuck, "The thread waits for a lock that it holds."
    assert not failures


class Abandoned:
    """A started coroutine that only a reference cycle keeps, until gc.collect() closes it."""

    def __init__(self, call):
        self.cycle, self.call = self, call


@pytest.mark.parametrize(
    ("collected", "grants", "waiting", "served_at"),
    [
        ((), ["granted"], 2, 6.0),
        (("holder",), ["granted"], 2, 6.0),
        (("queued",), ["granted"], 1, 4.0),
        (("granted",), ["granted", "queued"], 1, 6.0),
        (("holder", "granted", "queued"), ["granted", "live"], 0, 0.0),
    ],
    ids=["none", "holder", "queued", "granted", "all"],
)
def test_collection_inside_the_hand_over_leaves_a_sound_turn(
    clock, request, collected, grants, waiting, served_at
):
    # The collector can close an abandoned caller at any allocation, also on the thread
    # that is passing the turn on. Force it at that step and close real callers there.
    turn = sqlite.StartTurn()
    loop = clock.loop()
    callers, closed, granted = {}, [], []

    class Collecting:
        """Stand in for a waiter's loop at the one call that the hand-over makes to it."""

        def __init__(self, name):
            self.name = name

        def call_soon_threadsafe(self, *args):
            granted.append(self.name)
            loop.call_soon_threadsafe(*args)
            if len(granted) == 1:
                for name in collected:
                    del callers[name]
                gc.collect()

    async def call(name, open_by):
        try:
            token = await turn.acquire(open_by)
            try:
                await loop.create_future()
            finally:
                turn.release(token)
        finally:
            closed.append(name)

    async def start(name, open_by):
        caller = call(name, open_by)
        caller.send(None)
        callers[name] = Abandoned(caller)

    collecting = gc.isenabled()
    gc.disable()  # Only the forced collection may close these callers.
    try:
        for name, open_by in (("holder", 64.0), ("granted", 4.0), ("queued", 6.0)):
            loop.run_until_complete(start(name, open_by))
        live = clock.queue(turn, loop, 16.0)
        for name, waiter in zip(("granted", "queued", "live"), turn._queue, strict=True):
            waiter.loop = Collecting(name)
        holder = turn._holder
        bounded(turn, lambda: turn.release(holder))
        raw = dict(
            closed=sorted(closed),
            granted=list(granted),
            waiting=len(turn._queue),
            holder_queued=turn._holder in turn._queue,
            held=turn._holder is not None,
        )
        delivered = loop.run_until_complete(live)
    finally:
        for caller in callers.values():
            caller.call.close()
        if collecting:
            gc.enable()
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    assert raw == dict(
        closed=sorted(collected),
        granted=grants,
        waiting=waiting,
        holder_queued=False,
        held=True,
    )
    # A caller that nothing closed delays the live one until its own deadline at most.
    assert delivered == ("turn", served_at)
    assert not turn.held and turn.waiting == 0


def test_release_during_another_threads_look_reaches_the_next_caller(clock, monkeypatch):
    # A worker releases while a caller's thread is inside the turn. The worker does not
    # wait, and that thread hands the turn on when it leaves.
    turn = sqlite.StartTurn()
    loop = clock.loop()
    token = loop.run_until_complete(turn.acquire(8.0))
    waiter = clock.queue(turn, loop, 16.0)
    finished = []

    def look():
        if not finished:
            worker = threading.Thread(target=turn.release, args=(token,), daemon=True)
            worker.start()
            worker.join(5)
            finished.append(not worker.is_alive())
        return clock.now

    with monkeypatch.context() as patch:
        patch.setattr(sqlite, "monotonic", look)
        assert turn.holds(token)  # The look began before the release.
    assert finished == [True]
    assert loop.run_until_complete(waiter) == ("turn", 0.0)
    assert not turn.held and turn.waiting == 0


class Bootstraps:
    """Record SQLite workers. Hold the first one inside its trace installation, or lose it."""

    def __init__(self, monkeypatch, hold=True):
        self.threads, self.errors, self.started_at = [], [], []
        self.arrived, self.resume = threading.Event(), threading.Event()
        self.lose = False
        connect = core.Connection.__await__
        install = sys.settrace
        previous = sys.unraisablehook

        def observe(proxy):
            self.threads.append(proxy._thread)
            self.started_at.append(monotonic())
            return connect(proxy)

        def trace(hook):
            thread = threading.current_thread()
            if hold and thread in self.threads[:1] and not self.arrived.is_set():
                self.arrived.set()
                assert self.resume.wait(30)
                if self.lose:
                    raise RuntimeError(BOOTSTRAP_ERROR)
            install(hook)

        def capture(details):
            if str(details.exc_value) == BOOTSTRAP_ERROR:
                self.errors.append(BOOTSTRAP_ERROR)
            else:
                previous(details)

        monkeypatch.setattr(core.Connection, "__await__", observe)
        monkeypatch.setattr(sys, "unraisablehook", capture)
        if threading.gettrace() is None:
            monkeypatch.setattr(threading, "_trace_hook", lambda *_: None)
        monkeypatch.setattr(sys, "settrace", trace)

    async def wait_for_first(self):
        assert await asyncio.to_thread(self.arrived.wait, 10)


async def outcome(opening):
    try:
        return await opening
    except TimeoutError as error:
        return str(error)
    except (asyncio.CancelledError, StorageWorkerUnavailable) as error:
        return type(error).__name__


@pytest.mark.parametrize("end", ["collected", "awaited"])
async def test_collected_open_leaves_its_turn_to_the_worker(tmp_path, monkeypatch, request, end):
    # Close a real open inside the turn's lock while its worker is in bootstrap. The
    # worker still ends the turn, and the connection that nobody claimed is closed.
    turn = sqlite.StartTurn()
    bootstraps = Bootstraps(monkeypatch)
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "left.sqlite")))
    dialect = engine.sync_engine.dialect
    args, params = dialect.create_connect_args(engine.url)
    native, unraisable = [], []
    done = asyncio.Event()
    loop = asyncio.get_running_loop()

    class Native(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            native.append("opened")

        def close(self):
            super().close()
            native.append("closed")
            loop.call_soon_threadsafe(done.set)

    params.update(timeout=30.0, factory=Native)
    opening = sqlite._open(turn, dialect, args, params)
    delivered = None
    try:
        if end == "awaited":
            task = asyncio.create_task(opening)
            await bootstraps.wait_for_first()
        else:
            opening.send(None)
            await bootstraps.wait_for_first()
            caller = Abandoned(opening)
            del opening
            monkeypatch.setattr(
                sys, "unraisablehook", lambda d: unraisable.append(repr(d.exc_value))
            )

            def collect():
                nonlocal caller
                with turn._lock:
                    del caller
                    gc.collect()

            bounded(turn, collect)
        in_bootstrap = turn.held
        bootstraps.resume.set()
        if end == "awaited":
            db = await task
            delivered = type(db).__name__
            turn_after_delivery = turn.held
            db.driver_connection._connection.interrupt()
            await db.driver_connection.close()
        else:
            turn_after_delivery = False
        await asyncio.wait_for(done.wait(), timeout=10)
    finally:
        bootstraps.resume.set()
        for thread in bootstraps.threads:
            await asyncio.to_thread(thread.join, 10)
    raw = dict(held_in_bootstrap=in_bootstrap, native=native, unraisable=unraisable)
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    assert raw == dict(held_in_bootstrap=True, native=["opened", "closed"], unraisable=[])
    assert delivered == (None if end == "collected" else "AsyncAdapt_aiosqlite_connection")
    assert not turn_after_delivery and not turn.held
    assert not any(thread.is_alive() for thread in bootstraps.threads)


def engines_for(tmp_path, **timeouts):
    return {
        name: database_engine(
            URL.create("sqlite", database=str(tmp_path / f"{name}.sqlite")), timeout_ms=timeout
        )
        for name, timeout in timeouts.items()
    }


@pytest.mark.parametrize("loop_state", ["blocked", "running"])
def test_open_proceeds_while_the_holders_loop_is_blocked(
    tmp_path, monkeypatch, request, loop_state
):
    # The first caller's loop stops running while its worker is in bootstrap, and stays so
    # until the second caller, who has two seconds, has its outcome. Nothing but the worker
    # can end the turn.
    bootstraps = Bootstraps(monkeypatch)
    engines = engines_for(tmp_path, first=30_000, second=2_000)
    wait = sqlite._OpenFile.wait_for_bootstrap
    started, finished = threading.Event(), threading.Event()
    delivered = {}

    async def block(self, physical):
        if threading.current_thread() is thread:
            await asyncio.wait((physical,), timeout=0)  # The physical open starts the worker.
            assert bootstraps.arrived.wait(10)
            bootstraps.resume.set()
            started.set()
            if loop_state == "blocked":
                assert finished.wait(30)
        await wait(self, physical)

    async def read(name):
        try:
            return await outcome(read_one(engines[name]))
        finally:
            await engines[name].dispose()

    monkeypatch.setattr(sqlite._OpenFile, "wait_for_bootstrap", block)
    thread = threading.Thread(
        target=lambda: delivered.update(first=asyncio.run(read("first"))), daemon=True
    )
    thread.start()
    try:
        assert started.wait(10)
        delivered["second"] = asyncio.run(read("second"))
        blocked = "first" not in delivered
    finally:
        bootstraps.resume.set()
        finished.set()
        thread.join(30)
    request.node.user_properties.extend(
        [
            ("raw", json.dumps(dict(first_still_open=blocked))),
            ("delivered", json.dumps(delivered)),
        ]
    )
    assert delivered == dict(first=1, second=1)
    assert blocked or loop_state == "running"
    assert not sqlite.START_TURN.held and sqlite.START_TURN.waiting == 0


@pytest.mark.parametrize("end", ["entry", "death", "not-cancelled"])
async def test_cancelled_caller_keeps_the_turn_while_its_worker_starts(
    tmp_path, monkeypatch, request, end
):
    bootstraps = Bootstraps(monkeypatch)
    # Let the cleanup of the cancelled caller end before the worker enters, or let it
    # last until the worker has died.
    monkeypatch.setattr(sqlite, "FAILED_OPEN_WAIT_SECONDS", 20.0 if end == "death" else 0.05)
    engines = engines_for(tmp_path, first=30_000, second=30_000)
    first = asyncio.create_task(outcome(read_one(engines["first"])))
    second = None
    try:
        await bootstraps.wait_for_first()
        if end != "not-cancelled":
            first.cancel()
        if end == "entry":
            await first
        second = asyncio.create_task(outcome(read_one(engines["second"])))
        # Give the second open time to start its worker if nothing orders it.
        await asyncio.wait((second,), timeout=0.5)
        raw = dict(
            started_in_bootstrap=len(bootstraps.threads),
            held=sqlite.START_TURN.held,
            queued=sqlite.START_TURN.waiting,
        )
        bootstraps.lose = end == "death"
        bootstraps.resume.set()
        delivered = await asyncio.gather(first, second)
    finally:
        bootstraps.resume.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
        for engine in engines.values():
            await engine.dispose()
    raw.update(starts=len(bootstraps.threads), bootstrap=bootstraps.errors)
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    # Both claims last thirty seconds, so only the worker's entry or death let the next in.
    assert monotonic() - bootstraps.started_at[0] < 30
    assert raw == dict(
        started_in_bootstrap=1,
        held=True,
        queued=1,
        starts=2,
        bootstrap=[BOOTSTRAP_ERROR] if end == "death" else [],
    )
    assert delivered == [1 if end == "not-cancelled" else "CancelledError", 1]
    assert not sqlite.START_TURN.held and sqlite.START_TURN.waiting == 0


OPEN_TIMEOUT = "The SQLite connection open timed out."


@pytest.mark.parametrize("worker", ["stuck", "stuck-cancelled", "entering"])
async def test_worker_that_never_enters_delays_others_until_its_deadline(
    tmp_path, monkeypatch, request, worker
):
    # The first limit of the turn. Its bound is the open deadline of the stuck engine.
    bootstraps = Bootstraps(monkeypatch, hold=worker != "entering")
    monkeypatch.setattr(sqlite, "FAILED_OPEN_WAIT_SECONDS", 0.05)
    engines = engines_for(tmp_path, stuck=3_000, shorter=1_000, longer=30_000)
    begun = monotonic()
    tasks = {"stuck": asyncio.create_task(outcome(read_one(engines["stuck"])))}
    try:
        if worker != "entering":
            await bootstraps.wait_for_first()
        if worker == "stuck-cancelled":
            tasks["stuck"].cancel()
        for name in ("shorter", "longer"):
            tasks[name] = asyncio.create_task(outcome(read_one(engines[name])))
        delivered = dict(zip(tasks, await asyncio.gather(*tasks.values()), strict=True))
    finally:
        bootstraps.resume.set()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        for engine in engines.values():
            await engine.dispose()
        for thread in bootstraps.threads:
            await asyncio.to_thread(thread.join, 10)
    raw = dict(starts=len(bootstraps.threads), last_start=bootstraps.started_at[-1] - begun)
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    if worker == "entering":
        assert delivered == dict(stuck=1, shorter=1, longer=1) and raw["starts"] == 3
    else:
        first = OPEN_TIMEOUT if worker == "stuck" else "CancelledError"
        assert delivered == dict(stuck=first, shorter=OPEN_TIMEOUT, longer=1)
        assert raw["starts"] == 2 and raw["last_start"] >= 3
    assert not sqlite.START_TURN.held and sqlite.START_TURN.waiting == 0


@pytest.mark.parametrize("loop_state", ["stopped", "running"])
def test_granted_open_on_a_stopped_loop_delays_others_until_its_deadline(
    tmp_path, request, loop_state
):
    # The second limit of the turn. Its bound is the open deadline of the granted caller.
    turn = sqlite.START_TURN
    engines = engines_for(tmp_path, granted=3_000, shorter=1_000, longer=30_000)
    owner = asyncio.new_event_loop()
    token = owner.run_until_complete(turn.acquire(owner.time() + 60))
    begun = monotonic()
    granted = owner.create_task(outcome(read_one(engines["granted"])))
    raw, delivered = {}, {}

    async def follow():
        try:
            names = ("shorter", "longer")
            results = await asyncio.gather(*(outcome(read_one(engines[name])) for name in names))
            raw["seconds"] = monotonic() - begun
            delivered.update(zip(names, results, strict=True))
        finally:
            for name in names:
                await engines[name].dispose()

    try:
        owner.run_until_complete(asyncio.wait_for(queue_behind(turn), timeout=5))
        turn.release(token)
        raw["granted"] = turn.held and turn.waiting == 0
        if loop_state == "running":
            owner.run_until_complete(granted)
        asyncio.run(follow())
        delivered["granted"] = owner.run_until_complete(granted)
    finally:
        turn.release(token)
        owner.run_until_complete(asyncio.gather(granted, return_exceptions=True))
        owner.run_until_complete(engines["granted"].dispose())
        owner.run_until_complete(owner.shutdown_default_executor())
        owner.close()
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    assert raw["granted"]
    if loop_state == "running":
        assert delivered == dict(granted=1, shorter=1, longer=1)
    else:
        assert delivered == dict(granted=OPEN_TIMEOUT, shorter=OPEN_TIMEOUT, longer=1)
        assert raw["seconds"] >= 3
    assert not turn.held and turn.waiting == 0


async def test_queued_open_lets_its_loop_run(tmp_path):
    turn = sqlite.START_TURN
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "loop.sqlite")))
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.001)
            ticks += 1

    try:
        async with holding(turn):
            pending = asyncio.create_task(read_one(engine))
            ticker = asyncio.create_task(tick())
            await asyncio.wait_for(queue_behind(turn), timeout=5)
            await asyncio.sleep(0.05)
            ticker.cancel()
            assert ticks > 0 and not pending.done() and turn.waiting == 1
        assert await pending == 1
    finally:
        await engine.dispose()
    assert not turn.held and turn.waiting == 0


async def test_exit_before_run_reads_liveness_before_entry():
    loop = asyncio.get_running_loop()

    def opening(thread):
        file = sqlite._OpenFile(sqlite3.Connection, loop.time() + 5)
        file.driver_thread = thread
        return file

    def finished(cls=threading.Thread):
        thread = cls(target=lambda: None)
        thread.start()
        thread.join()
        return thread

    # A worker that died in bootstrap: started, dead and never entered.
    dead = opening(finished())

    # A worker that enters its target while liveness is read and has exited when
    # that read returns. Reading entry first would report this worker as lost.
    class EntersDuringLivenessRead(threading.Thread):
        def is_alive(self):
            alive = super().is_alive()
            fast.run_entered.set()
            return alive

    fast = opening(finished(EntersDuringLivenessRead))
    unassigned = opening(threading.Thread(target=lambda: None))
    release = threading.Event()
    live = threading.Thread(target=release.wait, args=(10,))
    live.start()
    slow = opening(live)
    try:
        classified = dict(
            dead_before_run=dead.exited_before_run(),
            fast_run_then_exit=fast.exited_before_run(),
            identity_not_assigned=unassigned.exited_before_run(),
            slow_but_live=slow.exited_before_run(),
        )
    finally:
        release.set()
        live.join(10)
    assert fast.run_entered.is_set()
    assert classified == dict(
        dead_before_run=True,
        fast_run_then_exit=False,
        identity_not_assigned=False,
        slow_but_live=False,
    )
