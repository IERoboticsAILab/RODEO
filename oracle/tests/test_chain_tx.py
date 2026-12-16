"""The oracle's transactions, event watcher and verdict retries, without a chain.

On 2026-12-16 the approval of task 12 would revert ("Already assigned"): the gas
estimate said so, the oracle sent it anyway with a fixed gas, it reverted, and the
oracle logged "Approved task 12". The task stayed assigned and the robot was never paid.
"""
import threading
from types import SimpleNamespace as NS

import pytest
from web3.exceptions import ContractLogicError

from oracle_node.chain import ChainClient, TxFailed
from oracle_node.events import EventWatcher


class FakeEth:
    def __init__(self, status=1, estimate_error=None, replay_error=None):
        self.status, self.estimate_error, self.replay_error = status, estimate_error, replay_error
        self.sent = []
        self.gas_price = 1
        self.account = NS(sign_transaction=lambda tx, private_key: NS(raw_transaction=b"raw"))

    def get_transaction_count(self, addr, which):
        return 7

    def send_raw_transaction(self, raw):
        self.sent.append(raw)
        return b"\x12" * 32

    def wait_for_transaction_receipt(self, txh):
        return {"status": self.status, "blockNumber": 100}

    def call(self, tx, block):
        if self.replay_error:
            raise self.replay_error
        return b""


def chain_with(eth):
    c = ChainClient.__new__(ChainClient)
    c.web3 = NS(eth=eth)
    c.settings = NS(gas_price_override=0, min_gas_price=0, gas_multiplier=1.2)
    c.oracle_addr = "0x00000000000000000000000000000000000000E3"
    c.oracle_key = "0x" + "11" * 32
    c._tx_lock = threading.RLock()
    c._last_nonce = None
    return c


def fn(estimate_error=None):
    def estimate_gas(_):
        if estimate_error:
            raise estimate_error
        return 100000
    return NS(estimate_gas=estimate_gas,
              build_transaction=lambda d: {**d, "to": "0xTM", "data": "0xabcd"})


def test_a_transaction_that_would_revert_is_not_sent():
    eth = FakeEth()
    c = chain_with(eth)
    with pytest.raises(TxFailed) as e:
        c.send_tx(fn(ContractLogicError("execution reverted: Already assigned")))
    assert e.value.reason == "Already assigned"
    assert eth.sent == []


def test_rpc_trouble_in_the_estimate_still_sends():
    eth = FakeEth()
    c = chain_with(eth)
    rcpt = c.send_tx(fn(ConnectionError("timeout")))
    assert rcpt["status"] == 1 and len(eth.sent) == 1


def test_a_mined_revert_raises_with_the_reason(monkeypatch):
    eth = FakeEth(status=0, replay_error=ContractLogicError("execution reverted: Already assigned"))
    c = chain_with(eth)
    with pytest.raises(TxFailed) as e:
        c.send_tx(fn())
    assert e.value.reason == "Already assigned" and e.value.tx_hash


def test_approve_prints_only_after_success(capsys):
    eth = FakeEth(status=0, replay_error=ContractLogicError("execution reverted: Already assigned"))
    c = chain_with(eth)
    c.tm = NS(functions=NS(oracleFulfill=lambda tid, ok, reason: fn()))
    with pytest.raises(TxFailed):
        c.approve(12)
    assert "Approved" not in capsys.readouterr().out
    eth.status = 1
    c.approve(12)
    assert "Approved task 12" in capsys.readouterr().out


def test_watcher_skips_pruned_ranges_and_retries_others():
    """The cursor moves past a pruned range; an ordinary error retries the same range."""
    calls, seen = [], []

    class Chain:
        settings = NS(start_block=0, log_chunk=100, event_poll_sec=0.01)
        web3 = NS(eth=NS(block_number=350))
        contract = None

    w = EventWatcher.__new__(EventWatcher)
    w.chain, w.web3 = Chain, Chain.web3
    w.stop_event = threading.Event()
    w._processing, w._lock = set(), threading.Lock()
    w.start_block, w.chunk, w.poll_s = 0, 100, 0.01
    flaky = {"left": 1}

    def poll(lo, hi, *a):
        calls.append((lo, hi))
        if lo == 0:
            raise ValueError({"code": 4444, "message": "pruned history unavailable"})
        if lo == 100 and flaky["left"]:
            flaky["left"] -= 1
            raise ValueError("429 Too Many Requests")
        seen.append((lo, hi))
        if hi == 350:
            w.stop_event.set()
    w.poll = poll
    w.start(on_request=lambda tid: None)          # starts at max(0, 350 - 1000) = 0
    assert (0, 99) in calls and (0, 99) not in seen  # pruned: skipped, not retried
    assert calls.count((100, 199)) == 2               # transient: read again
    assert seen[-1] == (300, 350)


# ---------------------------------------------------------------- verdict retries
def _node(results, still_waiting=True):
    """The oracle node's _send_verdict with a scripted chain."""
    from rodeo_oracle.oracle import RodeoOracle as OracleNode
    n = OracleNode.__new__(OracleNode)
    logs = []
    n.log = NS(info=lambda m: logs.append(("info", m)), warning=lambda m: logs.append(("warn", m)),
               error=lambda m: logs.append(("error", m)))
    n.settings = NS(verdict_retries=2, verdict_retry_s=0)
    sent = []

    def send(*a):
        sent.append(a)
        r = results.pop(0)
        if r is not True:
            raise TxFailed(r, "0xabc")
    n.chain = NS(approve=lambda tid: send(tid), reject=lambda tid, why: send(tid, why),
                 get_task=lambda tid: NS(), is_inbox_for_this_oracle=lambda t: still_waiting)
    return n, logs, sent


class _Now:                      # threading.Timer stand-in: run at once
    def __init__(self, s, f, args=()):
        self.f, self.args, self.daemon = f, args, True

    def start(self):
        self.f(*self.args)


def test_failed_verdict_is_retried_then_recorded(monkeypatch):
    pytest.importorskip("rclpy")
    monkeypatch.setattr(threading, "Timer", _Now)
    n, logs, sent = _node(["Already assigned", True])
    n._send_verdict(12, NS(ok=True, reason=""))
    assert len(sent) == 2
    assert any("NOT recorded" in m and "retry 1/2" in m for _, m in logs)


def test_verdict_that_keeps_failing_is_flagged_for_a_person(monkeypatch):
    pytest.importorskip("rclpy")
    monkeypatch.setattr(threading, "Timer", _Now)
    n, logs, sent = _node(["Already assigned"] * 3)
    assert n._send_verdict(12, NS(ok=True, reason="")) is False
    assert len(sent) == 3
    assert "needs a person" in logs[-1][1]


def test_no_retry_once_the_task_no_longer_awaits_a_verdict(monkeypatch):
    pytest.importorskip("rclpy")
    monkeypatch.setattr(threading, "Timer", _Now)
    n, logs, sent = _node(["Task not awaiting a verdict"], still_waiting=False)
    n._send_verdict(12, NS(ok=False, reason="weight"))
    assert len(sent) == 1 and logs[-1][0] == "warn"
