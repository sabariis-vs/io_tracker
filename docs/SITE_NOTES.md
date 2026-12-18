# IO tracker: build, site use, overlap chain

Streams IO state changes from the YRC1000 to a PC for debugging the
arc-overlap (arc restart) failure. **Read only**: the controller app calls
`mpReadIO` and nothing that writes IO or variables.

```
PC  run_tracker.py (Tkinter)  --TCP 20000: WATCH/STOP/STATUS-->  CmdTask  (normal pri)
                              <--UDP 20001: changes + 1 s snapshot--  ScanTask (high pri, 1 ms)
```

| Path | What |
|---|---|
| `controller/mpMain.c` | `mpUsrRoot` → `IotrkStart()` |
| `controller/iotrk.c`, `iotrk.h` | scanner, UDP sender, TCP command server |
| `pc/run_tracker.py` | GUI launcher, Python 3.8+, stdlib only (no pip install) |
| `pc/iotracker/` | ladder parser, protocol, tracker, CSV log, GUI |
| `pc/tests/` | `python -m unittest tests.test_core` (run from `pc/`) |
| `logs/` | CSV per watch list, created on first send |

## 1. Build and install

1. In the MotoPlus IDE create an Executable project (e.g. `IOTRACKER`) with
   `controller/mpMain.c`, `iotrk.c` and `iotrk.h`, and build `IOTRACKER.out`.
   The `.yrcProj` file is git-ignored; use the same build settings as DEPLOY.
2. Install it on the controller next to DEPLOY, the same way DEPLOY was installed.
   DEPLOY stays as it is.
3. On boot the controller prints `[IOTRK] listening on 20000`. If it prints
   `[IOTRK] ... create failed` instead, a task slot was refused. DEPLOY is not affected.

Resources used: 1 high-priority task, 1 normal-priority task, 3 sockets
(TCP listen, TCP client, UDP), and TCP port 20000.

## 2. On site

1. PC on the controller LAN. **Windows firewall: allow Python on UDP 20001**,
   or the GUI connects but no data arrives.
2. `python pc\run_tracker.py`. `controller_data/CIOPRG.LST` loads automatically.
   Load the site's own CIOPRG.LST if it differs.
3. Enter the controller IP and click **Connect**. The status panel should show `tick_us` and `scans`.
4. Selection defaults: **External IN/OUT + Network** groups from the ladder, plus the
   **arc-overlap chain preset**, giving 156 signals in total. The limit is 1024.
5. Click **Send watch list**. The Live tab fills in. Rows changed in the last 2 s
   turn yellow, and rows that are ON are green.
6. Reproduce the overlap failure. Every change is written to `logs/io_*.csv` with
   the controller timestamp (`ctrl_ms`, 1 ms) and the PC time.
7. Click **Status** now and then. If `backoffs` > 0, the scan exceeded 0.3 ms and the
   controller slowed itself down. `max_us` shows the worst scan. **Period** sets
   it manually (1–50 ms).

The watch list keeps streaming after the GUI disconnects, until the next
**Send** or **Stop**.

### Reading the log
- `EVT`: a change reported by the controller.
- `RESYNC`: a change found only by the 1 s snapshot, because the event datagram was lost.
- `GAP`: datagrams missing.
- `INIT`: state at watch start (CSV only).

The ladder scan is 2 ms (Concurrent IO manual, Table 1-1). A pulse shorter than one scan can
be missed by any reader (HW1483602 note on `mpReadIO`).

## 3. Overlap chain: what to watch (from CIOPRG.LST + DEPLOY source)

```
MotoPlus                         ladder                                  arc function
60131 RESRT TRIG --+--> 79984 R1 restart req --> 41140 RESTR1 --> (restart) 51540 RESTARTNG1
60133 restart mem  |    79985 R2 restart req --> 41200 RESTR2               51543 RETURNR1
                   |       cleared by: 51543/51603, 79946, 80013 TEACH, 79931 (M114 timer)
                   +--> 79970 restart start --> 70010 start request
                           needs: 20010 | 20070 | 60101  (EXT START, one-shot 79947),
                                  NOT 50070, 79980, 60107
MotoPlus waits on M112 == 8 (WAND 8,#60130 when 60131 and not 79965)
```

Points to check first:
- **#20010 / #20070 (external inputs)** feed both the start path (`79970` → `70010`) and
  the one-shot `79947`. An external start arriving at the wrong moment, or chattering,
  directly affects the restart. This is the most likely external interference.
- **#80013 TEACH** clears `79984/79985/79971-79974` and resets `79975`.
- **#79931** (2 s timer M114 after `60133`) kills the restart request. If the restart
  takes longer than that, the request is dropped.
- **#25125 / #25105** (welder ready): DEPLOY raises "WELDER not ready" from these.
- DEPLOY sets **#60150** (weave interrupt pulse) and **#60151**, and waits on **#79900**.
  None of the three appears anywhere in CIOPRG.LST. #79900 is never driven, and
  #60150/#60151 go nowhere through the ladder.

Not tracked: M registers (out of scope for now; M000–M559 can still be typed into
"Extra addresses", e.g. `M112`, M560+ cannot be read at all), BMOV ranges (ignored by
request), and #87014–#87017 (outside every `mpReadIO` range).
