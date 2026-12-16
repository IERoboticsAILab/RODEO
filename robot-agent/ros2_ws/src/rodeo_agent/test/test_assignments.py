"""The agent's bookkeeping of assignments, with the chain and the robot stubbed out.

A task that failed, was rejected or unassigned here, and was then re-activated by its
creator comes back with the SAME id. It must run again. Before, a permanent `seen` set
ignored it ("task 5 assigned" logged four times on 2026-12-11, the robot never moved).
"""
import queue
import threading
from types import SimpleNamespace as NS

import pytest

from rodeo_agent.agent_node import RodeoAgent

WALLET = "0xF31E405a68CAa3f021027395d7A7D2F6987d917f"


class Log:
    def __init__(self):
        self.lines = []

    def info(self, m):
        self.lines.append(("info", m))

    def warning(self, m):
        self.lines.append(("warn", m))

    def error(self, m):
        self.lines.append(("error", m))


def agent(outcomes):
    """outcomes: task id -> list of what each execute() does: "ok" (proof submitted,
    awaits the oracle), "fail" (run failed), "skip" (not assigned on chain)."""
    a = RodeoAgent.__new__(RodeoAgent)        # no ROS node: only the bookkeeping
    a.cfg = NS(wallet=WALLET)
    a.log = Log()
    a.lock = threading.Lock()
    a.work = queue.Queue()
    a.held = set()
    a.awaiting = {}
    a.running = None
    a.unassigned_while_running = set()
    a.charging_task = None
    a.runs = []
    resumed = []
    a._resume = lambda ids, why: resumed.append(why)
    a.resumed = resumed

    def execute(tid):
        a.runs.append(tid)
        what = outcomes[tid].pop(0)
        if what == "ok":
            with a.lock:
                a.awaiting[tid] = set()
    a.execute = execute
    return a


def drain(a):
    """Handle queued work items until none are left, as the worker thread does."""
    while True:
        try:
            kind, arg = a.work.get_nowait()
        except queue.Empty:
            return
        a._handle(kind, arg)


def assigned(a, tid):
    a._on_assigned(NS(task_id=tid, executor=WALLET, reward_wei=10**20))


def test_reactivated_task_after_a_failed_run_runs_again():
    a = agent({5: ["fail", "ok"]})
    assigned(a, 5); drain(a)
    assert a.runs == [5] and 5 not in a.held          # failed: let go of it
    assigned(a, 5); drain(a)                           # re-activated, assigned again
    assert a.runs == [5, 5] and 5 in a.awaiting


def test_reactivated_task_after_a_rejection_runs_again():
    a = agent({8: ["ok", "ok"]})
    assigned(a, 8); drain(a)
    a._verdict(8, False, "package weight changed in transit"); drain(a)
    assert 8 not in a.held and 8 not in a.awaiting
    assigned(a, 8); drain(a)
    assert a.runs == [8, 8]


def test_duplicate_assignment_while_held_is_ignored():
    a = agent({12: ["ok"]})
    assigned(a, 12); assigned(a, 12); drain(a)
    assert a.runs == [12]
    assigned(a, 12); drain(a)                          # still awaiting the oracle
    assert a.runs == [12]
    assert any("ignored" in m for _, m in a.log.lines)


def test_task_not_assigned_on_chain_is_let_go():
    a = agent({7: ["skip", "ok"]})
    assigned(a, 7); drain(a)
    assert 7 not in a.held
    assigned(a, 7); drain(a)
    assert a.runs == [7, 7]


def test_unassigned_while_awaiting_the_oracle_stops_waiting(monkeypatch):
    monkeypatch.setattr(threading, "Timer", _ImmediateTimer)
    a = agent({12: ["ok", "ok"]})
    assigned(a, 12); drain(a)
    a._on_unassigned(NS(task_id=12)); drain(a)        # a person pressed Unassign
    assert 12 not in a.awaiting and 12 not in a.held
    assert any("unassigned on chain before the oracle answered" in m for _, m in a.log.lines)
    assigned(a, 12); drain(a)                          # re-activated later
    assert a.runs == [12, 12]


def test_rejection_reason_wins_over_its_own_unassignment(monkeypatch):
    timers = []
    monkeypatch.setattr(threading, "Timer", lambda s, f: timers.append(f) or _Noop())
    a = agent({9: ["ok"]})
    assigned(a, 9); drain(a)
    a._on_unassigned(NS(task_id=9))                    # same transaction, first log
    a._on_rejected(NS(task_id=9, reason="package weight differs")); drain(a)
    for f in timers:
        f()                                            # the 5 s timer fires later
    drain(a)
    warns = [m for k, m in a.log.lines if k == "warn"]
    assert len(warns) == 1 and "package weight differs" in warns[0]


class _ImmediateTimer:
    def __init__(self, s, f):
        self.f = f
        self.daemon = True

    def start(self):
        self.f()


class _Noop:
    daemon = True

    def start(self):
        pass
