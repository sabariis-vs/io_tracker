"""TCP command link and UDP receiver for the controller-side iotrk module."""
import queue
import socket
import threading
import time

from . import proto


class CommandError(Exception):
    pass


class Controller(object):
    """Line-based command client. One request, one reply line."""

    def __init__(self, host, port=proto.DEFAULT_TCP_PORT, timeout=3.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock = None
        self._buf = b""
        self._lock = threading.RLock()   # shared by GUI thread and Reconnector

    @property
    def connected(self):
        return self.sock is not None

    def connect(self):
        with self._lock:
            self.close()
            s = socket.create_connection((self.host, self.port), timeout=self.timeout)
            s.settimeout(self.timeout)
            self.sock = s
            self._buf = b""

    def close(self):
        with self._lock:
            if self.sock is not None:
                try:
                    self.sock.close()
                except OSError:
                    pass
            self.sock = None

    def command(self, line):
        with self._lock:
            if self.sock is None:
                raise CommandError("not connected")
            try:
                self.sock.sendall((line + "\n").encode("ascii"))
                while b"\n" not in self._buf:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        raise OSError("connection closed by controller")
                    self._buf += chunk
            except OSError as e:
                self.close()
                raise CommandError(str(e))
            reply, self._buf = self._buf.split(b"\n", 1)
            return reply.decode("ascii", "replace").strip()

    # -- commands ----------------------------------------------------------
    def ping(self):
        """Return (ctrl_ms, pc_mid_epoch_s, rtt_s)."""
        t0 = time.time()
        r = self.command("PING")
        t1 = time.time()
        parts = r.split()
        if len(parts) != 2 or parts[0] != "PONG":
            raise CommandError("bad PING reply: %r" % r)
        return int(parts[1]), (t0 + t1) / 2.0, t1 - t0

    def watch(self, udp_port, addrs):
        """Return (watch_id, n_ok, rejected_addrs)."""
        line = "WATCH %d %s" % (udp_port, " ".join(str(a) for a in addrs))
        r = self.command(line)
        parts = r.split()
        if not parts or parts[0] != "OK" or len(parts) < 4:
            raise CommandError(r)
        rej = []
        if "REJ" in parts:
            rej = [int(x) for x in parts[parts.index("REJ") + 1:] if x.isdigit()]
        return int(parts[1]), int(parts[2]), rej

    def stop(self):
        r = self.command("STOP")
        if not r.startswith("OK"):
            raise CommandError(r)

    def period(self, ms):
        r = self.command("PERIOD %d" % ms)
        if not r.startswith("OK"):
            raise CommandError(r)
        return int(r.split()[1])

    def status(self):
        r = self.command("STATUS")
        if not r.startswith("OK"):
            raise CommandError(r)
        out = {}
        for kv in r.split()[1:]:
            if "=" in kv:
                k, v = kv.split("=", 1)
                out[k] = v
        return out


class Reconnector(threading.Thread):
    """Keeps a Controller connected, retrying for as long as it runs.

    Not connected: try connect + PING every retry_s, forever.
    Connected:     PING every keepalive_s; a failed PING drops the link and
                   the retry loop starts again.

    Results go to `events` as (self, kind, data) so the GUI thread can drop
    events from a Reconnector it has already replaced:
      ("up",   (ctrl_ms, pc_mid, rtt))   link (re)established
      ("down", (attempt, error_text))    an attempt failed
      ("ping", (ctrl_ms, pc_mid, rtt))   keepalive answered
      ("lost", error_text)               keepalive failed, link closed
    """

    def __init__(self, ctrl, events, retry_s=2.0, keepalive_s=5.0):
        threading.Thread.__init__(self, name="iotrk-reconnect")
        self.daemon = True
        self.ctrl = ctrl
        self.events = events
        self.retry_s = retry_s
        self.keepalive_s = keepalive_s
        self._halt = threading.Event()

    def run(self):
        attempt = 0
        while not self._halt.is_set():
            if not self.ctrl.connected:
                attempt += 1
                try:
                    self.ctrl.connect()
                    ping = self.ctrl.ping()
                except (OSError, CommandError) as e:
                    self.ctrl.close()
                    if self._halt.is_set():
                        break
                    self.events.put((self, "down", (attempt, str(e))))
                    self._halt.wait(self.retry_s)
                    continue
                if self._halt.is_set():
                    break
                attempt = 0
                self.events.put((self, "up", ping))
            else:
                if self._halt.wait(self.keepalive_s):
                    break
                try:
                    self.events.put((self, "ping", self.ctrl.ping()))
                except CommandError as e:          # command() already closed the socket
                    self.events.put((self, "lost", str(e)))
        self.ctrl.close()

    def stop(self):
        self._halt.set()


class UdpReceiver(threading.Thread):
    """Receives datagrams and pushes (rx_time, Packet) into a queue."""

    def __init__(self, port=proto.DEFAULT_UDP_PORT, bind="0.0.0.0"):
        threading.Thread.__init__(self, name="iotrk-udp")
        self.daemon = True
        self.port = port
        self.queue = queue.Queue()
        self.bad = 0
        self._halt = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        except OSError:
            pass
        self.sock.bind((bind, port))
        self.sock.settimeout(0.2)

    def run(self):
        while not self._halt.is_set():
            try:
                data, _src = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                if self._halt.is_set():
                    break
                continue
            rx = time.time()
            pkt = proto.decode(data)
            if pkt is None:
                self.bad += 1
                continue
            self.queue.put((rx, pkt))

    def stop(self):
        self._halt.set()
        try:
            self.sock.close()
        except OSError:
            pass
