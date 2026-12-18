"""CSV change log. One file per watch list, flushed every write."""
import csv
import datetime
import os

from .groups import SHORT, fmt_addr, group_of
from .presets import label

HEADER = ["pc_time", "ctrl_ms", "seq", "kind", "address", "group", "label", "old", "new"]


def fmt_time(epoch):
    return datetime.datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


class CsvLog(object):
    def __init__(self, folder, watch_id, note=""):
        if not os.path.isdir(folder):
            os.makedirs(folder)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(folder, "io_%s_w%d.csv" % (stamp, watch_id))
        self._f = open(self.path, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        if note:
            self._f.write("# %s\n" % note)
        self._w.writerow(HEADER)
        self._f.flush()

    def write(self, records):
        for r in records:
            if r.kind == "GAP":
                self._w.writerow([fmt_time(r.pc_time), r.ctrl_ms, r.seq, "GAP",
                                  "", "", "%d datagram(s) lost" % r.new, "", ""])
                continue
            g = group_of(r.addr)
            self._w.writerow([
                fmt_time(r.pc_time), r.ctrl_ms, r.seq, r.kind, fmt_addr(r.addr),
                SHORT.get(g, ""), label(r.addr),
                "" if r.old is None else r.old, r.new,
            ])
        if records:
            self._f.flush()

    def close(self):
        try:
            self._f.close()
        except OSError:
            pass
