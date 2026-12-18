# FinFET 3-Track preset with one M1 track in three closed: both cuts at once.
# One pin-access M0 row per device row (as FinFET_3T_SH) and M1 tracks 1, 4,
# 7, ... closed (blocked_tracks, a resource limit relax_rule cannot reopen).
# Hard: AOI21_X1 and OAI22_X1 do not route as they are; only placement
# changes and dummy slots (a wider cell) are left to recover them.
TECH       = FinFET
HEIGHT_CONFIG = SH
CHANNEL    = 2F
TRACK      = 3
CPP        = 45
M1P        = 30
M1OF       = 0
CDL_FILE   = input/cdl/PROBE_2F4T.cdl
LAYER_FILE = input/layer/PROBE3_FinFET_2F_4T_4530OF0.json
CONFIG_OVERRIDES := \
  blocked_tracks={"M1":{"every":3,"offset":1}}
CELL_NAME = INV_X1\
             NAND2_X1\
             NOR2_X1\
             AOI21_X1\
             OAI22_X1
