/*
 * mpMain.c - IOTRACKER: standalone MotoPlus application.
 *
 * Runs alongside the arc-overlap DEPLOY app. All work is in iotrk.c:
 * one high-priority scan task and one normal-priority command server.
 * Read only - see iotrk.h.
 */
#include "motoPlus.h"
#include "iotrk.h"

void mpUsrRoot(int arg1, int arg2, int arg3, int arg4, int arg5,
               int arg6, int arg7, int arg8, int arg9, int arg10)
{
    IotrkStart();

    /* mpExitUsrRoot is a macro that already expands to a call. */
    mpExitUsrRoot;
}
