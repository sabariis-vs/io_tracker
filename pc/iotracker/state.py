"""Packet stream -> signal state + change records. No IO, no GUI.

Kinds of record produced:
  INIT    first value of a signal after a new watch list (from snapshot)
  EVT     change reported by the controller
  RESYNC  change found only by a snapshot - the event datagram was lost
  GAP     datagrams missing (seq jumped); value field holds the count
"""
import time

from .proto import PKT_EVENT, PKT_SNAPSHOT


class Signal(object):
    __slots__ = ("addr", "value", "changes", "last_ctrl_ms", "last_pc")

    def __init__(self, addr):
        self.addr = addr
        self.value = None
        self.changes = 0
        self.last_ctrl_ms = None
        self.last_pc = None


class Record(object):
    __slots__ = ("kind", "addr", "old", "new", "ctrl_ms", "pc_time", "seq")

    def __init__(self, kind, addr, old, new, ctrl_ms, pc_time, seq):
        self.kind = kind
        self.addr = addr
        self.old = old
        self.new = new
        self.ctrl_ms = ctrl_ms
        self.pc_time = pc_time
        self.seq = seq


class Tracker(object):
    def __init__(self):
        self.watch_id = None
        self.signals = {}
        self.clock_offset = None   # pc_epoch_s - ctrl_ms/1000
        self.next_seq = None
        self.stats = dict(pkts=0, events=0, snaps=0, gaps=0, resync=0, stale=0)

    # -- setup -------------------------------------------------------------
    def start_watch(self, watch_id, addrs):
        self.watch_id = watch_id
        self.signals = dict((a, Signal(a)) for a in addrs)
        self.next_seq = 0
        for k in self.stats:
            self.stats[k] = 0

    def set_clock(self, ctrl_ms, pc_mid):
        self.clock_offset = pc_mid - ctrl_ms / 1000.0

    def ctrl_to_pc(self, ctrl_ms, fallback):
        if self.clock_offset is None:
            return fallback
        return self.clock_offset + ctrl_ms / 1000.0

    # -- packets -----------------------------------------------------------
    def feed(self, pkt, rx_time=None):
        """Apply one decoded packet; return list of Records."""
        if rx_time is None:
            rx_time = time.time()
        if self.watch_id is None or pkt.watch_id != self.watch_id:
            self.stats["stale"] += 1
            return []

        out = []
        self.stats["pkts"] += 1
        pc_t = self.ctrl_to_pc(pkt.t_ms, rx_time)

        if self.next_seq is not None and pkt.seq != self.next_seq:
            missing = (pkt.seq - self.next_seq) & 0xFFFFFFFF
            if missing < 0x80000000:          # ahead: datagrams lost
                self.stats["gaps"] += missing
                out.append(Record("GAP", 0, None, missing, pkt.t_ms, pc_t, pkt.seq))
            # behind = reordered / duplicate: apply anyway, values are absolute
        if self.next_seq is None or ((pkt.seq - self.next_seq) & 0xFFFFFFFF) < 0x80000000:
            self.next_seq = (pkt.seq + 1) & 0xFFFFFFFF

        is_snap = pkt.type == PKT_SNAPSHOT
        if is_snap:
            self.stats["snaps"] += 1
        for addr, val in pkt.entries:
            s = self.signals.get(addr)
            if s is None:
                s = self.signals[addr] = Signal(addr)
            old = s.value
            if old == val:
                continue
            if old is None:
                kind = "INIT" if is_snap else "EVT"
            elif is_snap:
                kind = "RESYNC"
                self.stats["resync"] += 1
            else:
                kind = "EVT"
            if kind != "INIT":
                s.changes += 1
                self.stats["events"] += 1
            s.value = val
            s.last_ctrl_ms = pkt.t_ms
            s.last_pc = pc_t
            out.append(Record(kind, addr, old, val, pkt.t_ms, pc_t, pkt.seq))
        return out
