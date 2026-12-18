"""Wire format shared with io_tracker/iotrk.h. Little endian.

UDP header 20 bytes: b'IOTR' ver:u8 type:u8 n:u16 watch_id:u32 seq:u32 t_ms:u32
then n entries of 6 bytes: addr:u32 value:u16
"""
import struct

MAGIC = b"IOTR"
VERSION = 1
PKT_EVENT = 1
PKT_SNAPSHOT = 2

_HDR = struct.Struct("<4sBBHIII")
_ENT = struct.Struct("<IH")
HDR_SIZE = _HDR.size      # 20
ENTRY_SIZE = _ENT.size    # 6

DEFAULT_TCP_PORT = 20000
DEFAULT_UDP_PORT = 20001


class Packet(object):
    __slots__ = ("type", "watch_id", "seq", "t_ms", "entries")

    def __init__(self, type_, watch_id, seq, t_ms, entries):
        self.type = type_
        self.watch_id = watch_id
        self.seq = seq
        self.t_ms = t_ms
        self.entries = entries   # list of (addr, value)


def decode(data):
    """bytes -> Packet, or None if it is not one of ours."""
    if len(data) < HDR_SIZE:
        return None
    magic, ver, typ, n, wid, seq, t_ms = _HDR.unpack_from(data, 0)
    if magic != MAGIC or ver != VERSION or typ not in (PKT_EVENT, PKT_SNAPSHOT):
        return None
    if len(data) < HDR_SIZE + n * ENTRY_SIZE:
        return None
    ents = [_ENT.unpack_from(data, HDR_SIZE + i * ENTRY_SIZE) for i in range(n)]
    return Packet(typ, wid, seq, t_ms, ents)


def encode(typ, watch_id, seq, t_ms, entries):
    """Packet bytes. Used by the tests; the controller packs its own."""
    out = [_HDR.pack(MAGIC, VERSION, typ, len(entries), watch_id, seq, t_ms)]
    out.extend(_ENT.pack(a, v) for a, v in entries)
    return b"".join(out)
