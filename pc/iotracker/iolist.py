"""Plain-text IO list: the exact addresses to send to the controller.

Format (any mix of these):
    20010
    #20070, #25125 35107      several per line, comma or space separated
    M112                      register (M000-M559)
    ; comment                 ';' or '//' starts a comment, to end of line

'#' is an address prefix (#20010), so it cannot start a comment.
"""
from .groups import parse_addr


def parse_text(text):
    """Return (sorted unique addresses, list of (line_no, token) not understood)."""
    addrs = set()
    bad = []
    for no, line in enumerate(text.splitlines(), 1):
        for mark in (";", "//"):
            i = line.find(mark)
            if i >= 0:
                line = line[:i]
        for tok in line.replace(",", " ").split():
            a = parse_addr(tok)
            if a is None:
                bad.append((no, tok))
            else:
                addrs.add(a)
    return sorted(addrs), bad


def load(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        return parse_text(f.read())
