/*
 * iotrk.h - read-only IO change tracker, streamed over UDP.
 *
 * Drop-in module for an existing MotoPlus project. The YRC1000 starts only
 * ONE application file (HW1483598 1.3), so this is compiled into the
 * project that is already deployed, not installed as a second app.
 *
 * Task budget it uses: 1 x MP_PRI_TIME_NORMAL (command server)
 *                      1 x MP_PRI_TIME_CRITICAL (scanner + UDP sender)
 * The YRC1000 allows 3 normal and 1 high-priority task per application.
 *
 * READ ONLY. This module calls mpReadIO and nothing that writes IO or
 * variables. Keep it that way: the PC side relies on it to be safe to run
 * on a production cell.
 */
#ifndef IOTRK_H
#define IOTRK_H

#define IOTRK_TCP_PORT            20000   /* command server (text lines)      */
#define IOTRK_MAX_WATCH           1024    /* addresses per watch list         */
#define IOTRK_CHUNK               253     /* mpReadIO limit per call          */

#define IOTRK_DEFAULT_PERIOD_MS   1       /* ladder scan is 2 ms; sample faster */
#define IOTRK_MAX_PERIOD_MS       50
#define IOTRK_SNAPSHOT_MS         1000    /* full-state keyframe + heartbeat  */

/* A scan (all mpReadIO chunks + send) slower than this, three cycles in a
 * row, doubles the period. Protects the man-machine task on a busy cell. */
#define IOTRK_SCAN_BUDGET_MS      0.30
#define IOTRK_OVER_BUDGET_LIMIT   3

#define IOTRK_IDLE_TIMEOUT_S      60      /* TCP client silent this long -> drop */
#define IOTRK_RX_LINE_MAX         16384

/* UDP wire format, little endian, packed by hand:
 *   header 20 bytes:  'I''O''T''R' ver:u8 type:u8 n:u16
 *                     watch_id:u32 seq:u32 t_ms:u32
 *   n entries 6 bytes: addr:u32 value:u16
 * type 1 = change events, 2 = snapshot (full state, may span packets).
 * seq increments once per datagram for the life of the watch list.     */
#define IOTRK_PROTO_VER           1
#define IOTRK_PKT_EVENT           1
#define IOTRK_PKT_SNAPSHOT        2
#define IOTRK_HDR_SIZE            20
#define IOTRK_ENTRY_SIZE          6
#define IOTRK_PKT_MAX_ENTRIES     200     /* 1220-byte datagrams, under MTU */

/* Call once from mpUsrRoot, before mpExitUsrRoot. 0 = both tasks created,
 * -1 = a task could not be created (the host application is unaffected). */
int IotrkStart(void);

#endif /* IOTRK_H */
