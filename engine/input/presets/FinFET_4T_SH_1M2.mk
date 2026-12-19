# FinFET 4-Track with a single M2 track: M2 tracks 0, 1 and 3 of 4 closed
# (blocked_tracks, a resource limit relax_rule cannot reopen).
TECH       = FinFET
HEIGHT_CONFIG = SH
CHANNEL    = 2F
TRACK      = 4
CPP        = 45
M1P        = 30
M1OF       = 0
CDL_FILE   = input/cdl/PROBE_2F4T.cdl
LAYER_FILE = input/layer/PROBE3_FinFET_2F_4T_4530OF0.json
CONFIG_OVERRIDES := \
  blocked_tracks={"M2":{"indices":[0,1,3]}}
CELL_NAME = NAND2_X1\
             NOR2_X1\
             AOI21_X1\
             OAI22_X1\
             MUX2_X1
