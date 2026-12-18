/*
 * iotrk.c - read-only IO change tracker. See iotrk.h.
 *
 * Two tasks:
 *   CmdTask  (normal)        TCP text server on IOTRK_TCP_PORT. Receives
 *                            the watch list, validates it, hands it over.
 *   ScanTask (time critical) Every period: mpReadIO the watch list in
 *                            253-point chunks, diff against the last scan,
 *                            send the changes over UDP. Snapshot every
 *                            IOTRK_SNAPSHOT_MS so the PC can recover from
 *                            lost datagrams.
 *
 * Hand-over without locks (mpSemTake is not on the high-priority API list,
 * HW1483598 16.5.2): two list buffers. CmdTask fills the buffer the scanner
 * is NOT using, publishes it by bumping gGen, and waits for gAckGen to
 * catch up before it may touch a buffer again.
 *
 * A watch list stays active until the next WATCH or STOP, even when the
 * TCP client goes away.
 *
 * NO IO WRITING. The only controller data access in this file is
 * mpReadIO. Do not add mpWriteIO / mpPutUserVars / mpPutVarData here.
 */
#include "motoPlus.h"
#include "iotrk.h"

#include <string.h>
#include <stdio.h>

/* ------------------------------------------------------------------ */
/* shared state                                                        */
/* ------------------------------------------------------------------ */

typedef struct {
    unsigned long  n;
    unsigned long  watchId;
    unsigned long  dstIp;       /* network byte order, from the TCP peer */
    unsigned short dstPort;     /* host byte order                       */
    MP_IO_INFO     info[IOTRK_MAX_WATCH];
} IotrkList;

static IotrkList gList[2];

static volatile int           gReq    = -1;  /* buffer to scan, -1 = stopped */
static volatile unsigned long gGen    = 0;   /* bumped by CmdTask            */
static volatile unsigned long gAckGen = 0;   /* ScanTask has taken gGen      */
static volatile int           gPeriodMs = IOTRK_DEFAULT_PERIOD_MS;
static unsigned long          gNextWatchId = 1;

/* stats: written by ScanTask only, read by CmdTask */
static volatile unsigned long gNowMs;
static volatile unsigned long gScans;
static volatile unsigned long gReadErr;
static volatile unsigned long gSendErr;
static volatile unsigned long gSockErr;
static volatile unsigned long gPkts;
static volatile unsigned long gEvents;
static volatile unsigned long gBackoffs;
static volatile long          gLastScanUs;
static volatile long          gMaxScanUs;
static volatile int           gScanAlive;

/* ScanTask private */
static USHORT gVal[IOTRK_MAX_WATCH];
static USHORT gPrev[IOTRK_MAX_WATCH];
static unsigned char gPkt[IOTRK_HDR_SIZE + IOTRK_PKT_MAX_ENTRIES * IOTRK_ENTRY_SIZE];

/* CmdTask private */
static char gRx[IOTRK_RX_LINE_MAX];
static char gTx[512];
static char gRej[1600];            /* rejected addresses for the WATCH reply */

static void Log(const char *msg)
{
    printf("[IOTRK] %s\r\n", msg);     /* CmdTask only - never from ScanTask */
}

/* ------------------------------------------------------------------ */
/* time                                                                */
/* ------------------------------------------------------------------ */

static double TickMs(void)
{
    double t = (double)mpGetRtc();     /* YRC1000: float ms per tick, < 1 */
    return (t > 0.0) ? t : 1.0;
}

static int MsToTicks(int ms)
{
    double t = (double)ms / TickMs();
    int    n = (int)t;
    if ((double)n < t) n++;
    return (n < 1) ? 1 : n;
}

/* Monotonic ms on a stopwatch. Measured on the YRC1000 (arc-overlap
 * ao_sys.c): after Stop/Start, mpStopWatchGetTime returns the total since
 * the FIRST Start. The reading is a float, so the stopwatch is replaced
 * every minute to keep sub-0.01 ms resolution for scan-time measurement.
 * ScanTask is the only caller - no lock needed. */
#define IOTRK_WATCH_ROLL_MS 60000.0

static void  *sWatch;
static double sBaseMs;

static int ClockInit(void)
{
    sBaseMs = 0.0;
    sWatch  = mpStopWatchCreate(1);
    if (!sWatch) return -1;
    mpStopWatchStart(sWatch);
    return 0;
}

static double NowMs(void)
{
    double e, t;
    void  *fresh;

    if (!sWatch) return 0.0;
    mpStopWatchStop(sWatch);
    e = (double)mpStopWatchGetTime(sWatch);
    t = sBaseMs + e;
    if (e > IOTRK_WATCH_ROLL_MS && (fresh = mpStopWatchCreate(1)) != NULL) {
        mpStopWatchDelete(sWatch);
        sWatch  = fresh;
        sBaseMs = t;
    }
    mpStopWatchStart(sWatch);
    return t;
}

/* ------------------------------------------------------------------ */
/* address validation (HW1483602 9-5, mpReadIO)                        */
/* ------------------------------------------------------------------ */

static int AddrInRange(unsigned long a)
{
    static const unsigned long r[][2] = {
        {10, 5127},          /* universal input       */
        {10010, 15127},      /* universal output      */
        {20010, 25127},      /* external input        */
        {27010, 29567},      /* network input         */
        {30010, 35127},      /* external output       */
        {37010, 39567},      /* network output        */
        {40010, 41607},      /* specific input        */
        {50010, 53007},      /* specific output       */
        {60010, 60647},      /* interface panel       */
        {70010, 79997},      /* auxiliary relay       */
        {80010, 80647},      /* control status        */
        {82010, 82207},      /* pseudo input          */
        {1000000, 1000559},  /* register M000-M559    */
    };
    unsigned i;

    for (i = 0; i < sizeof(r) / sizeof(r[0]); i++) {
        if (a >= r[i][0] && a <= r[i][1]) {
            if (a >= 1000000) return 1;       /* registers: any index   */
            return (a % 10) <= 7;             /* bits: last digit 0..7  */
        }
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* UDP packing                                                         */
/* ------------------------------------------------------------------ */

static void Put16(unsigned char *p, unsigned long v)
{
    p[0] = (unsigned char)(v & 0xFF);
    p[1] = (unsigned char)((v >> 8) & 0xFF);
}

static void Put32(unsigned char *p, unsigned long v)
{
    p[0] = (unsigned char)(v & 0xFF);
    p[1] = (unsigned char)((v >> 8) & 0xFF);
    p[2] = (unsigned char)((v >> 16) & 0xFF);
    p[3] = (unsigned char)((v >> 24) & 0xFF);
}

typedef struct {
    int                sd;
    struct sockaddr_in to;
    unsigned long      watchId;
    unsigned long      seq;
    unsigned long      tMs;
    int                type;
    int                n;
} PktCtx;

static void PktFlush(PktCtx *c)
{
    long sent;

    if (c->n == 0) return;
    gPkt[0] = 'I'; gPkt[1] = 'O'; gPkt[2] = 'T'; gPkt[3] = 'R';
    gPkt[4] = (unsigned char)IOTRK_PROTO_VER;
    gPkt[5] = (unsigned char)c->type;
    Put16(gPkt + 6, (unsigned long)c->n);
    Put32(gPkt + 8, c->watchId);
    Put32(gPkt + 12, c->seq);
    Put32(gPkt + 16, c->tMs);

    sent = mpSendTo(c->sd, (void *)gPkt,
                    (size_t)(IOTRK_HDR_SIZE + c->n * IOTRK_ENTRY_SIZE), 0,
                    (struct sockaddr *)&c->to, sizeof(c->to));
    if (sent < 0) gSendErr++;
    else          gPkts++;
    c->seq++;      /* consumed even on failure: the PC then sees a gap */
    c->n = 0;
}

static void PktAdd(PktCtx *c, int type, unsigned long addr, USHORT v)
{
    unsigned char *e;

    if (c->n > 0 && c->type != type) PktFlush(c);
    c->type = type;
    e = gPkt + IOTRK_HDR_SIZE + c->n * IOTRK_ENTRY_SIZE;
    Put32(e, addr);
    Put16(e + 4, (unsigned long)v);
    if (++c->n >= IOTRK_PKT_MAX_ENTRIES) PktFlush(c);
}

/* ------------------------------------------------------------------ */
/* ScanTask - high priority. Only APIs from the HW1483598 16.5.2       */
/* high-priority list: mpReadIO, mpTaskDelay, mpGetRtc, mpStopWatch*,  */
/* mpSocket, mpSendTo. No printf, no semaphores.                       */
/* ------------------------------------------------------------------ */

static int ReadAll(const IotrkList *L, USHORT *val)
{
    unsigned long i, k;

    for (i = 0; i < L->n; i += k) {
        k = L->n - i;
        if (k > IOTRK_CHUNK) k = IOTRK_CHUNK;
        if (mpReadIO((MP_IO_INFO *)&L->info[i], &val[i], (LONG)k) != 0) return -1;
    }
    return 0;
}

static void ScanTask(void)
{
    int           cur = -1;
    unsigned long myGen = 0;
    int           needSnap = 0;
    double        lastSnap = 0.0;
    int           period = -1, ticks = 1, over = 0;
    double        t0, t1;
    long          us;
    unsigned long i;
    IotrkList    *L;
    PktCtx        c;

    memset(&c, 0, sizeof(c));
    c.sd = -1;
    ClockInit();
    gScanAlive = 1;

    for (;;) {
        if (period != gPeriodMs) {
            period = gPeriodMs;
            ticks  = MsToTicks(period);
        }
        mpTaskDelay(ticks);

        t0 = NowMs();
        gNowMs = (unsigned long)t0;

        if (gGen != myGen) {               /* new list (or STOP) published */
            myGen = gGen;
            cur   = gReq;
            needSnap = 1;
            over  = 0;
            if (cur >= 0) {
                c.watchId = gList[cur].watchId;
                c.seq     = 0;
                c.n       = 0;
                memset(&c.to, 0, sizeof(c.to));
                c.to.sin_family      = AF_INET;
                c.to.sin_addr.s_addr = gList[cur].dstIp;
                c.to.sin_port        = mpHtons(gList[cur].dstPort);
            }
            gAckGen = myGen;
        }
        if (cur < 0) continue;

        if (c.sd < 0) {
            c.sd = mpSocket(AF_INET, SOCK_DGRAM, 0);
            if (c.sd < 0) { gSockErr++; continue; }
        }

        L = &gList[cur];
        if (ReadAll(L, gVal) != 0) { gReadErr++; continue; }
        gScans++;
        c.tMs = (unsigned long)t0;

        if (needSnap) {
            for (i = 0; i < L->n; i++)
                PktAdd(&c, IOTRK_PKT_SNAPSHOT, L->info[i].ulAddr, gVal[i]);
            PktFlush(&c);
            memcpy(gPrev, gVal, L->n * sizeof(USHORT));
            needSnap = 0;
            lastSnap = t0;
        } else {
            /* events first, so a due snapshot agrees with them */
            for (i = 0; i < L->n; i++) {
                if (gVal[i] != gPrev[i]) {
                    PktAdd(&c, IOTRK_PKT_EVENT, L->info[i].ulAddr, gVal[i]);
                    gPrev[i] = gVal[i];
                    gEvents++;
                }
            }
            PktFlush(&c);
            if (t0 - lastSnap >= (double)IOTRK_SNAPSHOT_MS) {
                for (i = 0; i < L->n; i++)
                    PktAdd(&c, IOTRK_PKT_SNAPSHOT, L->info[i].ulAddr, gVal[i]);
                PktFlush(&c);
                lastSnap = t0;
            }
        }

        t1 = NowMs();
        us = (long)((t1 - t0) * 1000.0);
        gLastScanUs = us;
        if (us > gMaxScanUs) gMaxScanUs = us;

        if ((t1 - t0) > IOTRK_SCAN_BUDGET_MS) {
            if (++over >= IOTRK_OVER_BUDGET_LIMIT && gPeriodMs < IOTRK_MAX_PERIOD_MS) {
                int p = gPeriodMs * 2;
                gPeriodMs = (p > IOTRK_MAX_PERIOD_MS) ? IOTRK_MAX_PERIOD_MS : p;
                gBackoffs++;
                over = 0;
            }
        } else {
            over = 0;
        }
    }
}

/* ------------------------------------------------------------------ */
/* CmdTask - text protocol, one line per command, one line per reply   */
/*                                                                     */
/*   PING                      -> PONG <ctrl_ms>                       */
/*   WATCH <udp_port> <a> ...  -> OK <watch_id> <n_ok> <n_rej> [REJ a..]*/
/*   STOP                      -> OK                                   */
/*   PERIOD <ms>               -> OK <ms>                              */
/*   STATUS                    -> OK key=value ...                     */
/* ------------------------------------------------------------------ */

static int WaitReady(int sd, int seconds, int forWrite)
{
    struct timeval tv;
    fd_set fds;
    int n;

    FD_ZERO(&fds);
    FD_SET(sd, &fds);
    tv.tv_sec  = seconds;
    tv.tv_usec = 0;
    if (forWrite) n = mpSelect(sd + 1, (fd_set *)0, &fds, (fd_set *)0, &tv);
    else          n = mpSelect(sd + 1, &fds, (fd_set *)0, (fd_set *)0, &tv);
    return (n > 0) ? 1 : n;
}

static int SendLine(int sd, const char *s)
{
    int len = (int)strlen(s), sent = 0, n;

    while (sent < len) {
        if (WaitReady(sd, 5, 1) <= 0) return -1;
        n = mpSend(sd, (char *)(s + sent), len - sent, 0);
        if (n <= 0) return -1;
        sent += n;
    }
    return 0;
}

/* Skip spaces, parse an unsigned decimal. 1 = got one, 0 = end of line,
 * -1 = garbage. Advances *pp past the token. */
static int NextUInt(const char **pp, unsigned long *out)
{
    const char *p = *pp;
    unsigned long v = 0;
    int digits = 0;

    while (*p == ' ' || *p == ',' || *p == '\t') p++;
    if (*p == '\0') { *pp = p; return 0; }
    while (*p >= '0' && *p <= '9') {
        v = v * 10 + (unsigned long)(*p - '0');
        p++;
        digits++;
    }
    if (!digits || (*p && *p != ' ' && *p != ',' && *p != '\t')) {
        while (*p && *p != ' ' && *p != ',' && *p != '\t') p++;   /* skip token */
        *pp = p;
        return -1;
    }
    *pp = p;
    *out = v;
    return 1;
}

static int StartsWith(const char *s, const char *w)
{
    size_t n = strlen(w);
    return strncmp(s, w, n) == 0 && (s[n] == '\0' || s[n] == ' ');
}

/* Publish buffer b (or -1 = stop) and wait for the scanner to take it. */
static int Publish(int b)
{
    int waited = 0;

    gReq = b;
    gGen++;
    while (gAckGen != gGen) {
        if (!gScanAlive || waited > 1000) return -1;
        mpTaskDelay(MsToTicks(5));
        waited += 5;
    }
    return 0;
}

/* The buffer the scanner is not on. Only valid once gAckGen == gGen. */
static int FreeBuffer(void)
{
    return (gReq == 0) ? 1 : 0;
}

static void DoWatch(int sd, const char *args, unsigned long peerIp)
{
    const char   *p = args;
    unsigned long port = 0, a;
    unsigned long nOk = 0, nRej = 0;
    int           b, rc;
    size_t        used;
    IotrkList    *L;
    MP_IO_INFO    probe;
    USHORT        v;

    if (NextUInt(&p, &port) != 1 || port == 0 || port > 65535) {
        SendLine(sd, "ERR WATCH needs <udp_port> <addr> ...\n");
        return;
    }
    if (gAckGen != gGen) {
        SendLine(sd, "ERR scanner busy, retry\n");
        return;
    }

    b = FreeBuffer();
    L = &gList[b];
    L->n = 0;

    gRej[0] = '\0';
    used = 0;
    for (;;) {
        rc = NextUInt(&p, &a);
        if (rc == 0) break;
        if (rc < 0) { nRej++; continue; }

        /* range check, then one real read: anything mpReadIO refuses
         * would fail the whole chunk in the scanner. */
        probe.ulAddr = a;
        if (!AddrInRange(a) || L->n >= IOTRK_MAX_WATCH ||
            mpReadIO(&probe, &v, 1) != 0) {
            nRej++;
            if (used + 12 < sizeof(gRej)) {
                used += (size_t)sprintf(gRej + used, " %lu", a);
            }
            continue;
        }
        L->info[L->n].ulAddr = a;
        L->n++;
        nOk++;
    }

    if (L->n == 0) {
        SendLine(sd, "ERR no valid addresses\n");
        return;
    }

    L->watchId = gNextWatchId++;
    L->dstIp   = peerIp;
    L->dstPort = (unsigned short)port;

    if (Publish(b) != 0) {
        SendLine(sd, "ERR scanner task not running\n");
        return;
    }

    {
        char head[96];
        sprintf(head, "OK %lu %lu %lu", L->watchId, nOk, nRej);
        SendLine(sd, head);
        if (nRej && used) {
            SendLine(sd, " REJ");
            SendLine(sd, gRej);
        }
        SendLine(sd, "\n");
    }
    sprintf(gTx, "watch %lu: %lu addresses -> udp port %lu (%lu rejected)",
            L->watchId, nOk, port, nRej);
    Log(gTx);
}

static void DoStatus(int sd)
{
    int cur = (gAckGen == gGen) ? gReq : -2;

    sprintf(gTx,
            "OK id=%lu n=%lu period_ms=%d scans=%lu last_us=%ld max_us=%ld "
            "events=%lu pkts=%lu readerr=%lu senderr=%lu sockerr=%lu "
            "backoffs=%lu tick_us=%ld ctrl_ms=%lu\n",
            (cur >= 0) ? gList[cur].watchId : 0UL,
            (cur >= 0) ? gList[cur].n : 0UL,
            gPeriodMs, gScans, gLastScanUs, gMaxScanUs,
            gEvents, gPkts, gReadErr, gSendErr, gSockErr,
            gBackoffs, (long)(TickMs() * 1000.0), gNowMs);
    SendLine(sd, gTx);
}

static void HandleLine(int sd, char *line, unsigned long peerIp)
{
    size_t n = strlen(line);
    const char *p;
    unsigned long v;

    while (n && (line[n - 1] == '\r' || line[n - 1] == ' ')) line[--n] = '\0';
    if (n == 0) return;

    if (StartsWith(line, "PING")) {
        sprintf(gTx, "PONG %lu\n", gNowMs);
        SendLine(sd, gTx);
    } else if (StartsWith(line, "WATCH")) {
        DoWatch(sd, line + 5, peerIp);
    } else if (StartsWith(line, "STOP")) {
        if (gAckGen != gGen || Publish(-1) != 0) SendLine(sd, "ERR scanner busy\n");
        else { SendLine(sd, "OK\n"); Log("stopped"); }
    } else if (StartsWith(line, "PERIOD")) {
        p = line + 6;
        if (NextUInt(&p, &v) != 1 || v < 1 || v > IOTRK_MAX_PERIOD_MS) {
            SendLine(sd, "ERR PERIOD 1..50\n");
        } else {
            gPeriodMs = (int)v;
            sprintf(gTx, "OK %d\n", gPeriodMs);
            SendLine(sd, gTx);
        }
    } else if (StartsWith(line, "STATUS")) {
        DoStatus(sd);
    } else {
        SendLine(sd, "ERR unknown command\n");
    }
}

static void Serve(int sd, unsigned long peerIp)
{
    int len = 0, n, i, start;

    for (;;) {
        if (WaitReady(sd, IOTRK_IDLE_TIMEOUT_S, 0) <= 0) return;
        if (len >= IOTRK_RX_LINE_MAX - 1) {
            SendLine(sd, "ERR line too long\n");
            return;
        }
        n = mpRecv(sd, gRx + len, IOTRK_RX_LINE_MAX - 1 - len, 0);
        if (n <= 0) return;
        len += n;

        start = 0;
        for (i = 0; i < len; i++) {
            if (gRx[i] == '\n') {
                gRx[i] = '\0';
                HandleLine(sd, gRx + start, peerIp);
                start = i + 1;
            }
        }
        if (start > 0) {
            memmove(gRx, gRx + start, (size_t)(len - start));
            len -= start;
        }
    }
}

static void CmdTask(void)
{
    int listenSd = -1, sd, one = 1, peerLen;
    struct sockaddr_in addr, peer;

    for (;;) {
        if (listenSd < 0) {
            listenSd = mpSocket(AF_INET, SOCK_STREAM, 0);
            if (listenSd < 0) { Log("mpSocket failed"); mpTaskDelay(MsToTicks(1000)); continue; }
            mpSetsockopt(listenSd, SOL_SOCKET, SO_REUSEADDR, (char *)&one, sizeof(one));
            memset(&addr, 0, sizeof(addr));
            addr.sin_family      = AF_INET;
            addr.sin_addr.s_addr = INADDR_ANY;
            addr.sin_port        = mpHtons(IOTRK_TCP_PORT);
            if (mpBind(listenSd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
                Log("mpBind failed - port in use?");
                mpClose(listenSd); listenSd = -1;
                mpTaskDelay(MsToTicks(5000));
                continue;
            }
            if (mpListen(listenSd, 1) < 0) {
                Log("mpListen failed");
                mpClose(listenSd); listenSd = -1;
                mpTaskDelay(MsToTicks(1000));
                continue;
            }
            Log("listening on 20000");
        }

        peerLen = sizeof(peer);
        sd = mpAccept(listenSd, (struct sockaddr *)&peer, &peerLen);
        if (sd < 0) { mpTaskDelay(MsToTicks(100)); continue; }

        Log("client connected");
        Serve(sd, (unsigned long)peer.sin_addr.s_addr);
        mpClose(sd);
        Log("client disconnected (watch list stays active)");
    }
}

/* ------------------------------------------------------------------ */
/* entry                                                               */
/* ------------------------------------------------------------------ */

int IotrkStart(void)
{
    int rc = 0;

    if (mpCreateTask(MP_PRI_TIME_CRITICAL, MP_STACK_SIZE, (FUNCPTR)ScanTask,
                     0, 0, 0, 0, 0, 0, 0, 0, 0, 0) < 0) {
        Log("ScanTask create failed");
        rc = -1;
    }
    if (mpCreateTask(MP_PRI_TIME_NORMAL, MP_STACK_SIZE, (FUNCPTR)CmdTask,
                     0, 0, 0, 0, 0, 0, 0, 0, 0, 0) < 0) {
        Log("CmdTask create failed");
        rc = -1;
    }
    return rc;
}
