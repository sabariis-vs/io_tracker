"""CIOPRG.LST parser: which IO addresses does the ladder reference?

Rules
- Only the program body is read: from the first PART line up to the first
  '//' section after it (//ALARM1, //MESSAGE1 ... are text, not ladder).
- BMOV lines are ignored on purpose. If a BMOV'd signal matters it shows up
  through the bits the ladder actually uses elsewhere.
- Register operands (Mxxx) are ignored.
- Byte operands of word instructions (MOV, WAND, WOR, WXOR, GSTR, GOUT, ...)
  name a byte #XXXX0 and expand to its 8 bits #XXXX0..#XXXX7.
"""
import re
from collections import OrderedDict

from .groups import group_of

BYTE_OPS = {
    "MOV", "WAND", "WOR", "WXOR", "WNOT", "GSTR", "GOUT", "CMP",
    "ADD", "SUB", "MUL", "DIV", "BIN", "BCD", "SHL", "SHR", "MOD",
}
SKIP_OPS = {"BMOV"}
OUTPUT_OPS = {"OUT", "GOUT", "SET", "RST", "PLS", "PLF"}

_ADDR = re.compile(r"#(\d+)")


class Ref(object):
    __slots__ = ("addr", "group", "lines", "driven")

    def __init__(self, addr, group):
        self.addr = addr
        self.group = group
        self.lines = []      # (line_no, source text)
        self.driven = False  # written by the ladder (OUT/GOUT target)


def parse(path):
    """Return OrderedDict addr -> Ref, sorted by address.

    The result also carries .unreadable: addresses the ladder uses that
    mpReadIO cannot read (e.g. #87014), so the GUI can say so."""
    with open(path, "r", encoding="latin-1") as f:
        text = f.read().splitlines()

    refs = {}
    unreadable = set()
    in_prog = False
    for no, raw in enumerate(text, 1):
        line = raw.strip()
        if not in_prog:
            if line.startswith("PART"):
                in_prog = True
            else:
                continue
        elif line.startswith("//"):
            break

        if line.startswith("PART"):
            line = line.split(None, 2)[2] if len(line.split()) > 2 else ""
        if not line:
            continue
        op = line.split()[0]
        if op in SKIP_OPS:
            continue

        found = [int(m) for m in _ADDR.findall(line)]
        if op in BYTE_OPS:
            addrs = []
            for a in found:
                if a % 10 == 0:
                    addrs.extend(range(a, a + 8))
                else:
                    addrs.append(a)
        else:
            addrs = found

        for a in addrs:
            g = group_of(a)
            if g is None:
                unreadable.add(a)
                continue
            r = refs.get(a)
            if r is None:
                r = refs[a] = Ref(a, g)
            r.lines.append((no, line))
            if op in OUTPUT_OPS:
                r.driven = True

    out = OrderedDict((a, refs[a]) for a in sorted(refs))
    out.unreadable = sorted(unreadable)
    return out
