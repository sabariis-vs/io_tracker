"""Arc-overlap debugging preset and signal labels.

Labels come from arc-overlap/controller-data/IFPANEL.DAT (panel captions),
from arc-overlap/src/mpMain.c / functions.c (what the MotoPlus app does
with the signal) and from reading the restart rungs of CIOPRG.LST.
They are hints for the site visit, not controller-authoritative names.
A trailing "?" marks a meaning inferred from the ladder, not from a manual.
"""

LABELS = {
    # --- MotoPlus app -> ladder (interface panel bits the app sets) -------
    60100: "MP: BLOCK REST",
    60101: "EXT START (panel)",
    60102: "MP: ext start trig",
    60105: "MP: TEACH SEL",
    60106: "MP: REMOTE SEL",
    60107: "MP: EXT BLOCK",
    60131: "MP: RESRT TRIG",
    60133: "MP: restart memory",
    60134: "MP: arc restart req",
    60135: "MP: block",
    60136: "MP: CURSOR MEM",
    60140: "MP: wire stick chk",
    60141: "MP: R1==R2 task",
    60144: "MP: ARCOF R1",
    60145: "MP: ARCOF R2",
    60150: "MP: weave intr",
    60151: "MP: stop req",
    # --- ladder -> MotoPlus app ------------------------------------------
    79900: "-> MP stop hold",
    79903: "-> MP R2 steprun",
    79913: "-> MP R1 steprun",
    79953: "BLOCK (ext block OK)",
    79981: "-> MP trigger",
    79982: "-> MP bypass",
    # --- restart / overlap chain in the ladder ---------------------------
    79931: "restart timeout M114",
    79942: "restart latch",
    79943: "restart done",
    79944: "R1+R2 same task",
    79946: "same-task returning",
    79947: "ext start one-shot",
    79955: "cursor mem latch",
    79956: "cursor mem edge",
    79957: "MP busy latch",
    79960: "R1 return edge",
    79961: "R2 return edge",
    79962: "R2 return latch",
    79964: "return seen",
    79965: "return clear",
    79970: "restart start (->70010)",
    79971: "R1 alone restart",
    79972: "R2 alone restart",
    79973: "R1 restart hold",
    79974: "R2 restart hold",
    79975: "restart reset",
    79976: "restart reset edge",
    79977: "R1 return latch",
    79980: "ARC INTERV",
    79983: "restart inhibit",
    79984: "R1 restart req",
    79985: "R2 restart req",
    79910: "restart counter",
    79911: "restart mem counter",
    70010: "start request",
    70044: "R1 wire stick",
    70244: "R2 wire stick",
    70062: "R1 welding sel?",
    70262: "R2 welding sel?",
    # --- arc welding specific IO ------------------------------------------
    40130: "R1 restart in?",
    40131: "R2 restart in?",
    41140: "RESTR1",
    41200: "RESTR2",
    51540: "RESTARTNG1",
    51543: "RETURNR1",
    51545: "CLR REST1",
    51600: "RESTRTNG2",
    51603: "RETURNR2",
    51605: "CLR REST2",
    50062: "MAC LOCK",
    50070: "RUNNING (start lamp)",
    50075: "JOB EDITING",
    50076: "JOG OPERATION",
    50156: "R2 arc stat?",
    50157: "R1 arc stat?",
    50270: "R1 active?",
    50271: "R2 active?",
    50320: "R1 arc on?",
    50321: "R2 arc on?",
    50360: "R1 arc stat 2?",
    50361: "R2 arc stat 2?",
    50400: "R1 arc section?",
    50401: "R2 arc section?",
    50440: "R1 INTERM OK?",
    50441: "R2 INTERM OK?",
    80011: "REM MODE",
    80013: "TEACH MODE",
    # --- external inputs that feed the restart start path ----------------
    20010: "EXT start in?",
    20070: "EXT start in 2?",
    25105: "R2 welder ready",
    25125: "R1 welder ready",
}

# Every signal on the MotoPlus <-> ladder <-> arc-restart path. Watch these
# together with the External / Network groups to see what else is moving
# while the overlap fails.
ARC_OVERLAP = sorted(LABELS)


def label(addr):
    return LABELS.get(addr, "")
