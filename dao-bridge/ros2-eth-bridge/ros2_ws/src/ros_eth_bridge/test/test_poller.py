"""EthPoller against a scripted chain (no RPC): progress, ordering, errors, pruning.

Run in the bridge image (it has web3):
  docker run --rm --entrypoint bash -v $PWD/dao-bridge/ros2-eth-bridge/ros2_ws/src/ros_eth_bridge:/pkg:ro \
    rodeo-bridge:ci -c 'cd /pkg && python3 -m pytest -q -p no:cacheprovider test'
"""
import json
import os
import sys
import types

import pytest
from eth_abi import encode
from eth_utils import event_abi_to_log_topic
from web3 import Web3

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG)

from eth.events.checkpoint import Checkpoint  # noqa: E402
from eth.events import decoder as dec  # noqa: E402
from eth.events import poller as poller_mod  # noqa: E402
from eth.events.poller import EthPoller  # noqa: E402

TM = "0x00000000000000000000000000000000000000A1"
SM = "0x00000000000000000000000000000000000000B2"


def _abi(name):
    a = json.load(open(os.path.join(PKG, "abi", name)))
    return a["abi"] if isinstance(a, dict) else a


W3_OFFLINE = Web3()
TM_C = W3_OFFLINE.eth.contract(address=Web3.to_checksum_address(TM), abi=_abi("TaskManager.json"))
SM_C = W3_OFFLINE.eth.contract(address=Web3.to_checksum_address(SM), abi=_abi("ServiceManager.json"))


def _topic(contract, name):
    for item in contract.abi:
        if item.get("type") == "event" and item["name"] == name:
            return bytes(event_abi_to_log_topic(item))
    raise KeyError(name)


def _log(contract, name, block, index, task_id, data_types=(), data=()):
    return {
        "address": contract.address,
        "topics": [_topic(contract, name), task_id.to_bytes(32, "big")],
        "data": encode(list(data_types), list(data)) if data_types else b"",
        "blockNumber": block, "logIndex": index, "transactionIndex": 0,
        "transactionHash": bytes(32), "blockHash": bytes(32), "removed": False,
    }


def assigned(block, index, tid):
    return _log(TM_C, "TaskAssigned", block, index, tid)


def rejected(block, index, tid, reason="weight"):
    return _log(TM_C, "TaskRejected", block, index, tid, ("string",), (reason,))


def verified(block, index, tid):
    return _log(TM_C, "TaskVerified", block, index, tid)


class FakeChain:
    """w3 stand-in: a tip, a list of logs, and scripted failures per (address, from_block)."""

    def __init__(self, tip, logs=(), fail=None):
        self.tip = tip
        self.logs = list(logs)
        self.fail = dict(fail or {})       # (address, from_block) -> Exception, raised once unless sticky
        self.sticky = set()
        self.calls = []
        self.eth = types.SimpleNamespace(get_logs=self.get_logs)

    @property
    def block_number(self):
        return self.tip

    def get_logs(self, params):
        addr, lo, hi = params["address"], params["fromBlock"], params["toBlock"]
        self.calls.append((addr, lo, hi))
        key = (addr, lo)
        if key in self.fail:
            exc = self.fail[key] if key in self.sticky else self.fail.pop(key)
            raise exc
        return [l for l in self.logs if l["address"] == addr and lo <= l["blockNumber"] <= hi]


@pytest.fixture(autouse=True)
def no_contract_calls(monkeypatch):
    # TaskAssigned decoding reads getTask() from the chain; keep the test offline
    monkeypatch.setattr(poller_mod, "_decode_task_assigned",
                        lambda args, block, reg: dec.TaskAssignedEvent(int(args["taskId"]), "0xrobot", 1))
    poller_mod._EVENT_TABLE[:] = [(c, n, poller_mod._decode_task_assigned if n == "TaskAssigned" else f)
                                  for c, n, f in poller_mod._EVENT_TABLE]


def make(chain, tmp_path, ckpt_data=None, chunk=100):
    path = str(tmp_path / "ckpt.json")
    if ckpt_data is not None:
        json.dump(ckpt_data, open(path, "w"))
    got = []
    w3 = types.SimpleNamespace(eth=chain)
    chain.eth = chain                               # w3.eth.block_number / w3.eth.get_logs
    reg = types.SimpleNamespace(task_manager=TM_C, service_manager=SM_C)
    p = EthPoller(w3, reg, Checkpoint(path), on_event=got.append, block_chunk=chunk)
    return p, got, path


def ids(got):
    return [(type(e).__name__, e.task_id) for e in got]


def test_quiet_chain_moves_the_cursor_to_the_tip(tmp_path):
    chain = FakeChain(tip=1000)
    p, got, path = make(chain, tmp_path, {"from_block": 501, "last_log": {"block": 501, "index": 0}})
    p._poll_once()
    assert json.load(open(path))["from_block"] == 1001          # saved although no event came
    n = len(chain.calls)
    assert n == 5 * 2                                            # 5 chunks x 2 contracts, not 7 events
    chain.tip = 1010
    p._poll_once()
    assert chain.calls[n:] == [(TM_C.address, 1001, 1010), (SM_C.address, 1001, 1010)]


def test_events_of_different_types_are_delivered_in_chain_order(tmp_path):
    # a rejection BELOW an assignment in the same chunk used to be dropped as "already seen"
    chain = FakeChain(tip=300, logs=[assigned(200, 0, 12), rejected(150, 3, 9), verified(250, 1, 7)])
    p, got, _ = make(chain, tmp_path, {"from_block": 101, "last_log": {"block": 100, "index": 0}}, chunk=500)
    p._poll_once()
    assert ids(got) == [("TaskRejectedEvent", 9), ("TaskAssignedEvent", 12), ("TaskVerifiedEvent", 7)]
    assert got[0].reason == "weight"


def test_rpc_error_stops_the_pass_and_the_chunk_is_read_again(tmp_path):
    chain = FakeChain(tip=400, logs=[assigned(150, 0, 5), assigned(250, 0, 6)],
                      fail={(SM_C.address, 201): ValueError("unexpected format {'grants': []}")})
    p, got, path = make(chain, tmp_path, {"from_block": 101, "last_log": {"block": 100, "index": 0}})
    p._poll_once()
    assert ids(got) == [("TaskAssignedEvent", 5)]                # chunk 201-300 not delivered yet
    assert json.load(open(path))["from_block"] == 201            # and not skipped
    p._poll_once()
    assert ids(got) == [("TaskAssignedEvent", 5), ("TaskAssignedEvent", 6)]
    assert json.load(open(path))["from_block"] == 401


def test_pruned_blocks_are_skipped_not_retried_forever(tmp_path):
    chain = FakeChain(tip=300, logs=[assigned(250, 0, 13)],
                      fail={(TM_C.address, 101): ValueError({"code": 4444, "message": "pruned history unavailable"})})
    chain.sticky.add((TM_C.address, 101))
    p, got, path = make(chain, tmp_path, {"from_block": 101, "last_log": {"block": 100, "index": 0}})
    p._poll_once()
    assert ids(got) == [("TaskAssignedEvent", 13)]
    assert json.load(open(path))["from_block"] == 301


def test_old_checkpoint_does_not_replay_the_last_event(tmp_path):
    # the old format stored the block of the last event; that block is read again
    chain = FakeChain(tip=600, logs=[assigned(500, 2, 12), verified(500, 3, 12), verified(550, 0, 4)])
    p, got, _ = make(chain, tmp_path, {"from_block": 500, "last_log": {"block": 500, "index": 2}})
    p._poll_once()
    assert ids(got) == [("TaskVerifiedEvent", 12), ("TaskVerifiedEvent", 4)]


def test_each_event_is_delivered_once_over_many_passes(tmp_path):
    chain = FakeChain(tip=150, logs=[assigned(120, 0, 1)])
    p, got, _ = make(chain, tmp_path, {"from_block": 101, "last_log": {"block": 0, "index": -1}})
    for tip in (150, 150, 260, 260):
        chain.tip = tip
        if tip == 260 and not any(l["blockNumber"] == 240 for l in chain.logs):
            chain.logs.append(verified(240, 0, 1))
        p._poll_once()
    assert ids(got) == [("TaskAssignedEvent", 1), ("TaskVerifiedEvent", 1)]


def test_first_start_begins_at_the_tip(tmp_path):
    chain = FakeChain(tip=5000, logs=[assigned(10, 0, 1)])
    p, got, path = make(chain, tmp_path)
    p._poll_once()
    assert got == [] and json.load(open(path))["from_block"] == 5001


def test_chain_restart_resets_the_cursor(tmp_path):
    chain = FakeChain(tip=50, logs=[assigned(20, 0, 3)])
    p, got, path = make(chain, tmp_path, {"from_block": 9000, "last_log": {"block": 8999, "index": 0}})
    p._poll_once()
    assert ids(got) == [("TaskAssignedEvent", 3)]
    assert json.load(open(path))["from_block"] == 51


def test_caught_up_cursor_is_not_mistaken_for_a_restart(tmp_path):
    chain = FakeChain(tip=1000)
    p, got, path = make(chain, tmp_path, {"from_block": 1001, "last_log": {"block": 900, "index": 0}})
    p._poll_once()
    assert json.load(open(path))["from_block"] == 1001 and chain.calls == []
