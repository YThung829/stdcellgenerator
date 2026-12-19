# FinFET with two M0 tracks: the 3-track row map with the middle M0 track
# (index 1 of 3) closed (blocked_tracks, a resource limit relax_rule cannot
# reopen). NAND2/NOR2 still route; larger cells need placement work or dummies.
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
  blocked_tracks={"M0":{"indices":[1]}}
CELL_NAME = NAND2_X1\
             NOR2_X1\
             AOI21_X1\
             OAI22_X1\
             MUX2_X1
