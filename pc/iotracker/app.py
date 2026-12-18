"""Tkinter GUI for the YRC1000 IO tracker."""
import os
import queue
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import iolist, ladder, proto
from .client import CommandError, Controller, Reconnector, UdpReceiver
from .csvlog import CsvLog, fmt_time
from .groups import GROUPS, SHORT, fmt_addr, group_of, parse_addr
from .presets import ARC_OVERLAP, label
from .state import Tracker

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
DEFAULT_LST = os.path.join(PROJECT, "controller_data", "CIOPRG.LST")
LOG_DIR = os.path.join(PROJECT, "logs")

MAX_WATCH = 1024
EVENT_ROWS = 5000
POLL_MS = 50
KEEPALIVE_MS = 10000
RECENT_S = 2.0


class App(object):
    def __init__(self, root):
        self.root = root
        root.title("YRC1000 IO tracker")
        root.geometry("1280x760")

        self.ctrl = None
        self.auto = None          # Reconnector while "keep trying" is active
        self.link_q = queue.Queue()
        self.last_watch = None    # (addrs, udp_port) last list sent; re-sent on every keep-trying connect
        self.rx = None
        self.tracker = Tracker()
        self.log = None
        self.refs = {}
        self.lst_path = None
        self.min_rtt = None
        self.recent = {}          # addr -> pc time of last change (for highlight)
        self.event_count = 0

        self.v_ip = tk.StringVar(value="192.168.255.1")
        self.v_tcp = tk.StringVar(value=str(proto.DEFAULT_TCP_PORT))
        self.v_udp = tk.StringVar(value=str(proto.DEFAULT_UDP_PORT))
        self.v_conn = tk.StringVar(value="not connected")
        self.v_lst = tk.StringVar(value="no ladder loaded")
        self.v_preset = tk.BooleanVar(value=True)
        self.v_extra = tk.StringVar(value="")
        self.io_file = None         # (path, addrs) when a .txt IO list is loaded
        self.v_io_file = tk.StringVar(value="")
        self.v_sel = tk.StringVar(value="selected: 0")
        self.v_period = tk.StringVar(value="1")
        self.v_ctrl_status = tk.StringVar(value="")
        self.v_bar = tk.StringVar(value="")
        self.v_pause = tk.BooleanVar(value=False)
        self.v_changed_only = tk.BooleanVar(value=False)
        self.v_groups = {}
        self.group_checks = {}

        self._build()
        if os.path.isfile(DEFAULT_LST):
            self.load_lst(DEFAULT_LST)
        self.root.after(POLL_MS, self.poll)
        self.root.after(KEEPALIVE_MS, self.keepalive)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ UI
    def _build(self):
        pw = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(pw, padding=6)
        right = ttk.Frame(pw, padding=(0, 6, 6, 6))
        pw.add(left, weight=0)
        pw.add(right, weight=1)

        # connection
        f = ttk.LabelFrame(left, text="Controller", padding=6)
        f.pack(fill=tk.X)
        for r, (txt, var, w) in enumerate((("IP", self.v_ip, 16),
                                          ("TCP port", self.v_tcp, 7),
                                          ("UDP port (this PC)", self.v_udp, 7))):
            ttk.Label(f, text=txt).grid(row=r, column=0, sticky="w")
            ttk.Entry(f, textvariable=var, width=w).grid(row=r, column=1, sticky="w", pady=1)
        b = ttk.Frame(f)
        b.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Button(b, text="Connect", command=self.connect).pack(side=tk.LEFT)
        ttk.Button(b, text="Keep trying", command=self.connect_auto).pack(side=tk.LEFT, padx=4)
        ttk.Button(b, text="Disconnect", command=self.disconnect).pack(side=tk.LEFT)
        ttk.Label(f, textvariable=self.v_conn, foreground="#555", wraplength=260).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # watch selection
        f = ttk.LabelFrame(left, text="Watch list", padding=6)
        f.pack(fill=tk.X, pady=(8, 0))
        b = ttk.Frame(f)
        b.pack(anchor="w")
        ttk.Button(b, text="Load IO list (.txt)...", command=self.pick_io_file).pack(side=tk.LEFT)
        ttk.Button(b, text="Clear", command=self.clear_io_file).pack(side=tk.LEFT, padx=4)
        ttk.Label(f, textvariable=self.v_io_file, foreground="#1a5fb4", wraplength=260).pack(anchor="w")
        ttk.Separator(f).pack(fill=tk.X, pady=4)
        ttk.Button(f, text="Load CIOPRG.LST...", command=self.pick_lst).pack(anchor="w")
        ttk.Label(f, textvariable=self.v_lst, foreground="#555", wraplength=260).pack(anchor="w")
        self.groups_frame = ttk.Frame(f)
        self.groups_frame.pack(fill=tk.X, pady=(4, 0))
        ttk.Checkbutton(f, text="Arc-overlap chain preset (%d)" % len(ARC_OVERLAP),
                        variable=self.v_preset, command=self.update_selection).pack(anchor="w", pady=(4, 0))
        ttk.Label(f, text="Extra addresses (e.g. 20010 #35107 M112):").pack(anchor="w", pady=(4, 0))
        e = ttk.Entry(f, textvariable=self.v_extra, width=36)
        e.pack(anchor="w", fill=tk.X)
        e.bind("<KeyRelease>", lambda _e: self.update_selection())
        ttk.Label(f, textvariable=self.v_sel).pack(anchor="w", pady=(4, 0))
        b = ttk.Frame(f)
        b.pack(anchor="w", pady=(4, 0))
        ttk.Button(b, text="Send watch list", command=self.send_watch).pack(side=tk.LEFT)
        ttk.Button(b, text="Stop", command=self.stop_watch).pack(side=tk.LEFT, padx=4)

        # scanner
        f = ttk.LabelFrame(left, text="Controller scanner", padding=6)
        f.pack(fill=tk.X, pady=(8, 0))
        r = ttk.Frame(f)
        r.pack(anchor="w")
        ttk.Label(r, text="Period ms").pack(side=tk.LEFT)
        ttk.Spinbox(r, from_=1, to=50, width=4, textvariable=self.v_period).pack(side=tk.LEFT, padx=4)
        ttk.Button(r, text="Set", command=self.set_period).pack(side=tk.LEFT)
        ttk.Button(r, text="Status", command=self.show_status).pack(side=tk.LEFT, padx=4)
        ttk.Label(f, textvariable=self.v_ctrl_status, foreground="#555", wraplength=260,
                  justify=tk.LEFT, font=("TkFixedFont", 8)).pack(anchor="w", pady=(4, 0))

        # right: live + events
        nb = ttk.Notebook(right)
        nb.pack(fill=tk.BOTH, expand=True)

        live = ttk.Frame(nb)
        nb.add(live, text="Live state")
        bar = ttk.Frame(live)
        bar.pack(fill=tk.X)
        ttk.Checkbutton(bar, text="Only signals that changed", variable=self.v_changed_only,
                        command=self.rebuild_live).pack(side=tk.LEFT)
        cols = ("addr", "label", "group", "value", "changes", "last")
        self.tv_live = self._tree(live, cols, (90, 200, 80, 60, 70, 180),
                                  ("Address", "Label", "Group", "Value", "Changes", "Last change"))
        self.tv_live.tag_configure("on", background="#d8f5d0")
        self.tv_live.tag_configure("recent", background="#ffe27a")

        ev = ttk.Frame(nb)
        nb.add(ev, text="Events")
        bar = ttk.Frame(ev)
        bar.pack(fill=tk.X)
        ttk.Checkbutton(bar, text="Pause view (logging continues)",
                        variable=self.v_pause).pack(side=tk.LEFT)
        ttk.Button(bar, text="Clear view", command=self.clear_events).pack(side=tk.LEFT, padx=6)
        ttk.Button(bar, text="Open log folder", command=self.open_logs).pack(side=tk.LEFT)
        cols = ("time", "ctrl", "kind", "addr", "label", "group", "change")
        self.tv_ev = self._tree(ev, cols, (170, 90, 60, 90, 200, 80, 70),
                                ("PC time", "Ctrl ms", "Kind", "Address", "Label", "Group", "Old > New"))
        self.tv_ev.tag_configure("RESYNC", background="#ffd0d0")
        self.tv_ev.tag_configure("GAP", background="#ff9e9e")
        self.tv_ev.tag_configure("INIT", foreground="#888")

        ttk.Label(self.root, textvariable=self.v_bar, relief=tk.SUNKEN, anchor="w",
                  padding=(6, 2)).pack(fill=tk.X, side=tk.BOTTOM)

    def _tree(self, parent, cols, widths, heads):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.BOTH, expand=True)
        tv = ttk.Treeview(frame, columns=cols, show="headings")
        for c, w, h in zip(cols, widths, heads):
            tv.heading(c, text=h)
            tv.column(c, width=w, anchor="w", stretch=(c == "label"))
        sb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        return tv

    # ------------------------------------------------------------ ladder
    def pick_lst(self):
        p = filedialog.askopenfilename(title="CIOPRG.LST", filetypes=[("Ladder", "*.LST *.lst"), ("All", "*")])
        if p:
            self.load_lst(p)

    def load_lst(self, path):
        try:
            self.refs = ladder.parse(path)
        except Exception as e:      # noqa: BLE001 - show any parse failure
            messagebox.showerror("Ladder", "Could not parse %s:\n%s" % (path, e))
            return
        self.lst_path = path
        txt = "%s: %d signals" % (os.path.basename(path), len(self.refs))
        if self.refs.unreadable:
            txt += "\nnot readable by mpReadIO: %s" % " ".join(fmt_addr(a) for a in self.refs.unreadable)
        self.v_lst.set(txt)
        for w in self.groups_frame.winfo_children():
            w.destroy()
        counts = {}
        for r in self.refs.values():
            counts[r.group] = counts.get(r.group, 0) + 1
        defaults = {"ext_in", "ext_out", "net_in", "net_out"}
        self.v_groups = {}
        ttk.Label(self.groups_frame, text="Ladder signals by group:").pack(anchor="w")
        for key, lab, _lo, _hi in GROUPS:
            n = counts.get(key, 0)
            if not n:
                continue
            v = tk.BooleanVar(value=key in defaults)
            self.v_groups[key] = v
            ttk.Checkbutton(self.groups_frame, text="%s (%d)" % (lab, n), variable=v,
                            command=self.update_selection).pack(anchor="w")
        self.update_selection()

    # ------------------------------------------------------------ IO list file
    def pick_io_file(self):
        p = filedialog.askopenfilename(title="IO list", filetypes=[("Text", "*.txt"), ("All", "*")])
        if p:
            self.load_io_file(p)

    def load_io_file(self, path):
        try:
            addrs, bad = iolist.load(path)
        except OSError as e:
            messagebox.showerror("IO list", "Could not read %s:\n%s" % (path, e))
            return
        if not addrs:
            messagebox.showwarning("IO list", "No valid IO addresses in %s" % path)
            return
        self.io_file = (path, addrs)
        txt = "IO list %s: %d addresses - this list is sent" % (os.path.basename(path), len(addrs))
        if bad:
            txt += "\nignored %d: %s" % (len(bad), " ".join(
                "%s (line %d)" % (t, n) for n, t in bad[:5]) + (" ..." if len(bad) > 5 else ""))
        self.v_io_file.set(txt)
        self.update_selection()

    def clear_io_file(self):
        self.io_file = None
        self.v_io_file.set("")
        self.update_selection()

    def selection(self):
        if self.io_file is not None:            # a loaded .txt list replaces everything else
            return list(self.io_file[1]), []
        sel = set()
        for a, r in self.refs.items():
            v = self.v_groups.get(r.group)
            if v is not None and v.get():
                sel.add(a)
        if self.v_preset.get():
            sel.update(ARC_OVERLAP)
        bad = []
        for tok in self.v_extra.get().replace(",", " ").split():
            a = parse_addr(tok)
            if a is None:
                bad.append(tok)
            else:
                sel.add(a)
        return sorted(sel), bad

    def update_selection(self):
        sel, bad = self.selection()
        txt = "selected: %d" % len(sel)
        if self.io_file is not None:
            txt += "  (from IO list file; groups/preset/extra ignored)"
        if len(sel) > MAX_WATCH:
            txt += "  (max %d - untick a group)" % MAX_WATCH
        if bad:
            txt += "  ignored: %s" % " ".join(bad)
        self.v_sel.set(txt)

    # ------------------------------------------------------------ network
    def _ports(self):
        try:
            return int(self.v_tcp.get()), int(self.v_udp.get())
        except ValueError:
            messagebox.showerror("Ports", "Ports must be numbers")
            return None

    def connect(self):
        ports = self._ports()
        if not ports:
            return
        self.disconnect()
        self.ctrl = Controller(self.v_ip.get().strip(), ports[0])
        try:
            self.ctrl.connect()
            self.sync_clock()
        except (OSError, CommandError) as e:
            self.v_conn.set("connect failed: %s" % e)
            self.ctrl = None
            return
        self.v_conn.set("connected to %s:%d" % (self.ctrl.host, self.ctrl.port))
        self.show_status()

    def connect_auto(self):
        """Connect and keep the link up: retry forever, and on every
        (re)connect send the last watch list again straight away."""
        ports = self._ports()
        if not ports:
            return
        self.disconnect()
        self.ctrl = Controller(self.v_ip.get().strip(), ports[0])
        self.auto = Reconnector(self.ctrl, self.link_q)
        self.auto.start()
        self.v_conn.set("trying to connect to %s:%d ..." % (self.ctrl.host, self.ctrl.port))

    def disconnect(self):
        if self.auto is not None:
            self.auto.stop()          # it closes its own controller
            self.auto = None
        elif self.ctrl:
            self.ctrl.close()
        self.ctrl = None
        self.v_conn.set("not connected (a running watch keeps streaming)")

    def handle_link_events(self):
        while True:
            try:
                src, kind, data = self.link_q.get_nowait()
            except queue.Empty:
                return
            if src is not self.auto:
                continue                      # from a Reconnector already replaced
            where = "%s:%d" % (self.ctrl.host, self.ctrl.port)
            if kind in ("up", "ping"):
                self._apply_ping(*data)
            if kind == "up":
                self.v_conn.set("connected to %s (keep trying on)" % where)
                if self.last_watch:
                    self.rearm_watch()        # every (re)connect: resend the last list at once
                self.show_status()
            elif kind == "down":
                attempt, err = data
                self.v_conn.set("waiting for controller %s - attempt %d failed: %s\n"
                                "retrying every %g s" % (where, attempt, err, self.auto.retry_s))
            elif kind == "lost":
                self.v_conn.set("link to %s lost (%s) - retrying" % (where, data))

    def _need_link(self):
        if self.ctrl is None:
            messagebox.showwarning("Controller", "Connect first")
            return False
        if self.auto is not None and not self.ctrl.connected:
            messagebox.showwarning("Controller", "Controller not reachable yet - still trying")
            return False
        if not self.ctrl.connected:
            try:
                self.ctrl.connect()
            except OSError as e:
                self.v_conn.set("reconnect failed: %s" % e)
                return False
        return True

    def sync_clock(self):
        ctrl_ms, pc_mid, rtt = self.ctrl.ping()
        self._apply_ping(ctrl_ms, pc_mid, rtt)
        return rtt

    def _apply_ping(self, ctrl_ms, pc_mid, rtt):
        if self.min_rtt is None or rtt < self.min_rtt:
            self.min_rtt = rtt
        if self.tracker.clock_offset is None or rtt <= max(0.005, 2 * self.min_rtt):
            self.tracker.set_clock(ctrl_ms, pc_mid)

    def ensure_rx(self, port):
        if self.rx is not None and self.rx.port == port:
            return True
        if self.rx is not None:
            self.rx.stop()
            self.rx = None
        try:
            self.rx = UdpReceiver(port)
        except OSError as e:
            messagebox.showerror("UDP", "Cannot listen on UDP %d:\n%s" % (port, e))
            return False
        self.rx.start()
        return True

    def send_watch(self):
        sel, _bad = self.selection()
        if not sel:
            messagebox.showwarning("Watch", "Nothing selected")
            return
        if len(sel) > MAX_WATCH:
            messagebox.showwarning("Watch", "%d signals selected, limit is %d" % (len(sel), MAX_WATCH))
            return
        ports = self._ports()
        if not ports or not self._need_link() or not self.ensure_rx(ports[1]):
            return
        try:
            self._start_watch(sel, ports[1], "")
        except CommandError as e:
            messagebox.showerror("Watch", "Controller refused the list:\n%s" % e)

    def rearm_watch(self):
        """Link (re)established in keep-trying mode: send the last list again."""
        sel, udp_port = self.last_watch
        if not self.ensure_rx(udp_port):
            return
        try:
            self._start_watch(sel, udp_port, "re-sent on connect")
        except CommandError as e:
            self.v_conn.set("reconnected, but re-sending the watch list failed: %s" % e)

    def _start_watch(self, sel, udp_port, why):
        self.sync_clock()
        wid, n_ok, rej = self.ctrl.watch(udp_port, sel)
        self.last_watch = (sel, udp_port)
        accepted = [a for a in sel if a not in set(rej)]
        self.tracker.start_watch(wid, accepted)
        self.recent.clear()
        self.event_count = 0
        if self.log:
            self.log.close()
        note = "watch %d, %d signals, ladder %s" % (wid, n_ok, self.lst_path or "-")
        if why:
            note += ", " + why
        self.log = CsvLog(LOG_DIR, wid, note)
        self.rebuild_live()
        self.clear_events()
        msg = "watch %d active: %d signals, logging to %s" % (wid, n_ok, self.log.path)
        if why:
            msg = "%s - %s" % (why, msg)
        if rej:
            msg += "\nrejected by controller: %s" % " ".join(fmt_addr(a) for a in rej[:40])
        self.v_conn.set(msg)

    def stop_watch(self):
        if not self._need_link():
            return
        try:
            self.ctrl.stop()
        except CommandError as e:
            messagebox.showerror("Stop", str(e))
            return
        self.tracker.watch_id = None
        self.last_watch = None
        if self.log:
            self.log.close()
            self.log = None
        self.v_conn.set("streaming stopped")

    def set_period(self):
        if not self._need_link():
            return
        try:
            ms = self.ctrl.period(int(self.v_period.get()))
            self.v_ctrl_status.set("period set to %d ms" % ms)
        except (ValueError, CommandError) as e:
            messagebox.showerror("Period", str(e))

    def show_status(self):
        if self.ctrl is None:
            return
        try:
            st = self.ctrl.status()
        except CommandError as e:
            self.v_ctrl_status.set("status failed: %s" % e)
            return None
        keys = ("id", "n", "period_ms", "scans", "last_us", "max_us", "events", "pkts",
                "readerr", "senderr", "sockerr", "backoffs", "tick_us")
        self.v_ctrl_status.set("\n".join("%-9s %s" % (k, st.get(k, "?")) for k in keys))
        if st.get("period_ms"):
            self.v_period.set(st["period_ms"])
        return st

    def keepalive(self):
        if self.ctrl is not None and self.auto is None:   # Reconnector does its own
            try:
                if not self.ctrl.connected:
                    self.ctrl.connect()
                self.sync_clock()
                self.v_conn.set(self.v_conn.get().replace("cmd link down - streaming continues\n", ""))
            except (OSError, CommandError):
                if "cmd link down" not in self.v_conn.get():
                    self.v_conn.set("cmd link down - streaming continues\n" + self.v_conn.get())
        self.root.after(KEEPALIVE_MS, self.keepalive)

    # ------------------------------------------------------------ data path
    def poll(self):
        self.handle_link_events()
        t_end = time.time() + 0.04
        changed = set()
        if self.rx is not None:
            while time.time() < t_end:
                try:
                    rx_time, pkt = self.rx.queue.get_nowait()
                except queue.Empty:
                    break
                recs = self.tracker.feed(pkt, rx_time)
                if not recs:
                    continue
                if self.log:
                    self.log.write(recs)
                for r in recs:
                    if r.kind != "GAP":
                        changed.add(r.addr)
                        if r.kind != "INIT":
                            self.recent[r.addr] = time.time()
                if not self.v_pause.get():
                    self.add_events(recs)

        now = time.time()
        for a in [a for a, t in self.recent.items() if now - t > RECENT_S]:
            del self.recent[a]
            changed.add(a)
        for a in changed:
            self.update_live_row(a)
        self.update_bar()
        self.root.after(POLL_MS, self.poll)

    def _live_values(self, a):
        s = self.tracker.signals.get(a)
        val = "" if s is None or s.value is None else s.value
        last = fmt_time(s.last_pc) if s is not None and s.last_pc and s.changes else ""
        return (fmt_addr(a), label(a), SHORT.get(group_of(a), ""), val,
                s.changes if s else 0, last)

    def _live_tags(self, a):
        s = self.tracker.signals.get(a)
        if a in self.recent:
            return ("recent",)
        if s is not None and s.value:
            return ("on",)
        return ()

    def rebuild_live(self):
        self.tv_live.delete(*self.tv_live.get_children())
        only = self.v_changed_only.get()
        for a in sorted(self.tracker.signals):
            s = self.tracker.signals[a]
            if only and not s.changes:
                continue
            self.tv_live.insert("", tk.END, iid=str(a), values=self._live_values(a),
                                tags=self._live_tags(a))

    def update_live_row(self, a):
        iid = str(a)
        if not self.tv_live.exists(iid):
            s = self.tracker.signals.get(a)
            if s is None or (self.v_changed_only.get() and not s.changes):
                return
            self.rebuild_live()
            return
        self.tv_live.item(iid, values=self._live_values(a), tags=self._live_tags(a))

    def add_events(self, recs):
        for r in recs:
            if r.kind == "INIT":          # initial state: CSV only, not the view
                continue
            if r.kind == "GAP":
                vals = (fmt_time(r.pc_time), r.ctrl_ms, "GAP", "", "%d datagram(s) lost" % r.new, "", "")
            else:
                old = "-" if r.old is None else r.old
                vals = (fmt_time(r.pc_time), r.ctrl_ms, r.kind, fmt_addr(r.addr), label(r.addr),
                        SHORT.get(group_of(r.addr), ""), "%s > %s" % (old, r.new))
            self.tv_ev.insert("", 0, values=vals, tags=(r.kind,))
            self.event_count += 1
        kids = self.tv_ev.get_children()
        if len(kids) > EVENT_ROWS:
            self.tv_ev.delete(*kids[EVENT_ROWS:])

    def clear_events(self):
        self.tv_ev.delete(*self.tv_ev.get_children())

    def update_bar(self):
        st = self.tracker.stats
        parts = ["watch %s" % (self.tracker.watch_id if self.tracker.watch_id is not None else "-"),
                 "pkts %d" % st["pkts"], "changes %d" % st["events"], "snapshots %d" % st["snaps"],
                 "lost %d" % st["gaps"], "resync %d" % st["resync"]]
        if self.rx is not None and self.rx.bad:
            parts.append("bad datagrams %d" % self.rx.bad)
        if self.log:
            parts.append("log %s" % os.path.basename(self.log.path))
        self.v_bar.set("   ".join(parts))

    def open_logs(self):
        if not os.path.isdir(LOG_DIR):
            os.makedirs(LOG_DIR)
        try:
            if os.name == "nt":
                os.startfile(LOG_DIR)        # noqa: S606 - local folder
            else:
                import subprocess
                subprocess.Popen(["xdg-open", LOG_DIR])
        except OSError as e:
            messagebox.showinfo("Logs", "%s\n(%s)" % (LOG_DIR, e))

    def on_close(self):
        if self.auto is not None:
            self.auto.stop()
        if self.log:
            self.log.close()
        if self.rx is not None:
            self.rx.stop()
        if self.ctrl is not None:
            self.ctrl.close()
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam" if os.name != "nt" else "vista")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
