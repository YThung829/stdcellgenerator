# FinFET 3-Track preset: the 4-track process with one M0 track per row removed.
# Same layer geometry (pitches, widths); the engine's SH 3T row map keeps one
# pin-access M0 row per device row instead of two. Used to make easy cells
# hard to route (scenario suite: "cut M0 tracks").
TECH       = FinFET
HEIGHT_CONFIG = SH
CHANNEL    = 2F
TRACK      = 3
CPP        = 45
M1P        = 30
M1OF       = 0
CDL_FILE   = input/cdl/PROBE_2F4T.cdl
LAYER_FILE = input/layer/PROBE3_FinFET_2F_4T_4530OF0.json
CELL_NAME = INV_X1\
             NAND2_X1\
             NOR2_X1\
             AOI21_X1
