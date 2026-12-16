"""
eth/events/poller.py — Block-range event poller for DAO contracts.

``EthPoller`` wraps the polling loop, chunked range iteration, and
deduplication against the checkpoint.  It is completely decoupled from ROS:
every event is delivered to a caller-supplied ``on_event`` callback as a
typed Python dataclass (from ``eth.events.decoder``).

No rospy / ros_eth_msgs imports.

Usage
-----
    from eth.events.checkpoint import Checkpoint
    from eth.events.poller import EthPoller

    ckpt   = Checkpoint()
    poller = EthPoller(w3, reg, ckpt, on_event=my_callback,
                       poll_interval=1.0, block_chunk=1000)
    poller.start()          # daemon thread; call poller.stop() to finish

    def my_callback(event):
        # event is one of the dataclasses in eth.events.decoder
        print(event)
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from eth.contracts import ContractRegistry
from eth.events.checkpoint import Checkpoint
from eth.events import decoder as dec

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# RPC helpers
# ---------------------------------------------------------------------------

def _get_logs(w3, address: str, from_block: int, to_block: int) -> list:
    """All logs of one contract over a block range: ONE eth_getLogs call, whatever
    the event (the poller used to make one call per event type: 7 per chunk)."""
    return w3.eth.get_logs({"address": address, "fromBlock": from_block, "toBlock": to_block})


def _is_pruned(exc: Exception) -> bool:
    """The RPC no longer has these blocks (a pruned node: e.g. publicnode's
    {'code': 4444, 'message': 'pruned history unavailable'}). Retrying won't help."""
    text = str(exc).lower()
    return "pruned" in text or "history unavailable" in text or "missing trie node" in text


def _event_topic(contract, event_name: str):
    """topic0 (keccak of the signature) of an event, from the contract's ABI."""
    from eth_utils import event_abi_to_log_topic
    for item in contract.abi:
        if item.get("type") == "event" and item.get("name") == event_name:
            return bytes(event_abi_to_log_topic(item))
    return None


def _topic0(log) -> bytes:
    t = log["topics"][0]
    return bytes(t) if not isinstance(t, str) else bytes.fromhex(t[2:] if t.startswith("0x") else t)


# ---------------------------------------------------------------------------
# Event descriptor table
# ---------------------------------------------------------------------------
# Each entry: (contract_attr, event_name, decode_fn)
# decode_fn receives (args_dict, block_number, reg) and returns a dataclass.

def _decode_task_registered(args, block, reg):
    return dec.decode_task_registered(args, block)

def _decode_task_assigned(args, block, reg):
    return dec.decode_task_assigned(args, reg.task_manager)

def _decode_task_unassigned(args, block, reg):
    return dec.decode_task_unassigned(args)

def _decode_task_verified(args, block, reg):
    return dec.decode_task_verified(args)

def _decode_task_rejected(args, block, reg):
    return dec.decode_task_rejected(args)

def _decode_service_registered(args, block, reg):
    return dec.decode_service_registered(args, reg.service_manager)

def _decode_service_busy_updated(args, block, reg):
    return dec.decode_service_busy_updated(args)


# (contract attribute on ContractRegistry, event name on ABI, decode wrapper)
_EVENT_TABLE = [
    ("task_manager",    "TaskRegistered",    _decode_task_registered),
    ("task_manager",    "TaskAssigned",      _decode_task_assigned),
    ("task_manager",    "TaskUnassigned",    _decode_task_unassigned),
    ("task_manager",    "TaskVerified",      _decode_task_verified),
    ("task_manager",    "TaskRejected",      _decode_task_rejected),
    ("service_manager", "ServiceRegistered", _decode_service_registered),
    ("service_manager", "ServiceBusyUpdated",_decode_service_busy_updated),
]


# ---------------------------------------------------------------------------
# EthPoller
# ---------------------------------------------------------------------------

class EthPoller:
    """
    Polls DAO contract events and delivers them as typed dataclasses.

    Parameters
    ----------
    w3:
        Connected Web3 instance.  Prefer an HTTP provider to avoid websocket
        recv contention with the tx-sending nodes.
    reg:
        :class:`~eth.contracts.ContractRegistry` holding all contract objects.
    checkpoint:
        :class:`~eth.events.checkpoint.Checkpoint` that persists the last
        processed block/log-index so restarts don't replay old events.
    on_event:
        Callable invoked for every new event.  Receives a single argument: a
        typed dataclass from :mod:`eth.events.decoder`.
    poll_interval:
        Seconds between poll cycles.
    block_chunk:
        Maximum number of blocks queried per ``eth_getLogs`` call.  Keep this
        below 2 000 for ganache and public nodes.
    """

    def __init__(
        self,
        w3,
        reg: ContractRegistry,
        checkpoint: Checkpoint,
        on_event: Callable,
        poll_interval: float = 1.0,
        block_chunk: int = 1000,
    ) -> None:
        self.w3 = w3
        self.reg = reg
        self.ckpt = checkpoint
        self.on_event = on_event
        self.poll_interval = poll_interval
        self.block_chunk = block_chunk

        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="EthPoller")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the background polling thread."""
        self._thread.start()
        logger.info("EthPoller started (interval=%.1fs, chunk=%d)",
                    self.poll_interval, self.block_chunk)

    def stop(self, timeout: float = 5.0) -> None:
        """Signal the polling thread to stop and wait for it to finish."""
        self._stop_event.set()
        self._thread.join(timeout=timeout)
        logger.info("EthPoller stopped")

    @property
    def is_running(self) -> bool:
        return self._thread.is_alive()

    # ------------------------------------------------------------------
    # Internal loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._poll_once()
            except Exception as exc:
                logger.warning("EthPoller error: %s", repr(exc))
            self._stop_event.wait(timeout=self.poll_interval)

    def _poll_once(self) -> None:
        latest = int(self.w3.eth.block_number)
        start  = self.ckpt.next_from_block(latest)

        # Chain-reset detection: if the stored cursor is ahead of the current
        # chain tip, a local chain (ganache / hardhat) was restarted.  Reset
        # the checkpoint to 0 so all events from the new deployment are seen.
        # (+1: after a clean pass the cursor is the block AFTER the tip.)
        if start > latest + 1:
            logger.warning(
                "EthPoller: checkpoint block %d > chain tip %d — "
                "chain restart detected, resetting cursor to 0",
                start, latest,
            )
            self.ckpt.reset()
            start = 0

        # Walk to the tip chunk by chunk and save the position after EVERY chunk
        # that was read in full, whether or not it held an event. (It used to move
        # only when an event arrived: after a quiet day each pass re-read the whole
        # day, ~1000 RPC calls, so a new assignment was seen minutes late.)
        cursor = start
        while cursor <= latest and not self._stop_event.is_set():
            upper = min(cursor + self.block_chunk - 1, latest)
            outcome = self._process_range(cursor, upper)
            if outcome == "retry":
                return          # transient RPC error: this chunk again next pass, nothing skipped
            if outcome == "pruned":
                logger.error(
                    "EthPoller: blocks %d-%d are no longer available from this RPC "
                    "(pruned history) - skipping them; any DAO event in them is lost "
                    "(an archive RPC would have them)", cursor, upper)
            self.ckpt.advance_to(upper + 1)
            self.ckpt.save()
            cursor = upper + 1

    def _event_index(self) -> dict:
        """{contract address: (contract, {topic0: (event_name, decode_fn)})}, built once."""
        if getattr(self, "_index", None) is None:
            index = {}
            for contract_attr, event_name, decode_fn in _EVENT_TABLE:
                contract = getattr(self.reg, contract_attr, None)
                if contract is None:
                    continue
                topic = _event_topic(contract, event_name)
                if topic is None:
                    logger.debug("contract %s has no event %s", contract_attr, event_name)
                    continue
                entry = index.setdefault(contract.address, (contract, {}))
                entry[1][topic] = (event_name, decode_fn)
            self._index = index
        return self._index

    def _process_range(self, from_block: int, to_block: int) -> str:
        """Read one chunk and deliver its events. Returns "ok", "retry" (an RPC
        error: nothing was delivered, read it again) or "pruned" (the RPC can never
        return these blocks)."""
        found = []
        for address, (contract, topics) in self._event_index().items():
            try:
                logs = _get_logs(self.w3, address, from_block, to_block)
            except Exception as exc:
                if _is_pruned(exc):
                    return "pruned"
                logger.warning("get_logs %s [%d-%d] failed: %s (retried next pass)",
                               address, from_block, to_block, exc)
                return "retry"
            for log in logs:
                if not log.get("topics"):
                    continue
                hit = topics.get(_topic0(log))
                if hit is not None:
                    found.append((int(log["blockNumber"]), int(log["logIndex"]), contract, hit, log))

        # Deliver in chain order across ALL event types. (Events used to be read and
        # delivered one type after another, with the "last delivered" cursor moved
        # as they went: an earlier event of a later type in the same chunk, e.g. a
        # TaskRejected below a TaskAssigned, was then dropped as already seen.)
        found.sort(key=lambda f: (f[0], f[1]))
        last_block, last_index = self.ckpt.last_cursor()
        for blk, idx, contract, (event_name, decode_fn), log in found:
            if blk < last_block or (blk == last_block and idx <= last_index):
                continue                      # delivered before (a chunk read again)
            try:
                args = getattr(contract.events, event_name)().process_log(log)["args"]
                self.on_event(decode_fn(args, blk, self.reg))
            except Exception as exc:
                logger.error("decode %s at block %d failed: %s", event_name, blk, exc)
            finally:
                self.ckpt.update_cursor(blk, idx)
        return "ok"
