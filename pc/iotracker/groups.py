"""IO address groups (HW1483602 9-5, mpReadIO address table)."""

# (key, label, first, last) - order is the display order in the GUI.
GROUPS = [
    ("gp_in",    "Universal (GP) IN   #0xxxx",   10,      5127),
    ("gp_out",   "Universal (GP) OUT  #1xxxx",   10010,   15127),
    ("ext_in",   "External IN         #2xxxx",   20010,   25127),
    ("net_in",   "Network IN          #27-29xxx", 27010,  29567),
    ("ext_out",  "External OUT        #3xxxx",   30010,   35127),
    ("net_out",  "Network OUT         #37-39xxx", 37010,  39567),
    ("spec_in",  "Specific IN         #4xxxx",   40010,   41607),
    ("spec_out", "Specific OUT        #5xxxx",   50010,   53007),
    ("panel",    "Interface panel     #6xxxx",   60010,   60647),
    ("aux",      "Aux relay           #7xxxx",   70010,   79997),
    ("ctrl",     "Control status      #8xxxx",   80010,   80647),
    ("pseudo",   "Pseudo IN           #82xxx",   82010,   82207),
    ("reg",      "Register M",                   1000000, 1000559),
]

SHORT = {
    "gp_in": "GP-IN", "gp_out": "GP-OUT", "ext_in": "EXT-IN", "net_in": "NET-IN",
    "ext_out": "EXT-OUT", "net_out": "NET-OUT", "spec_in": "SPEC-IN",
    "spec_out": "SPEC-OUT", "panel": "PANEL", "aux": "AUX", "ctrl": "CTRL",
    "pseudo": "PSEUDO", "reg": "REG",
}


def group_of(addr):
    """Group key for an address, or None if mpReadIO cannot read it."""
    for key, _label, lo, hi in GROUPS:
        if lo <= addr <= hi:
            if key != "reg" and addr % 10 > 7:
                return None
            return key
    return None


def fmt_addr(addr):
    """#00010 style for bits, M112 for registers."""
    if addr >= 1000000:
        return "M%03d" % (addr - 1000000)
    return "#%05d" % addr


def parse_addr(text):
    """'#20010', '20010', 'M112' -> int, or None."""
    t = text.strip().upper()
    if not t:
        return None
    try:
        if t.startswith("M"):
            n = int(t[1:])
            return 1000000 + n if 0 <= n <= 559 else None
        n = int(t.lstrip("#"))
    except ValueError:
        return None
    return n if group_of(n) else None
