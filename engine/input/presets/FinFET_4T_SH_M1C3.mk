# FinFET 4-Track preset with one M1 track in three closed (tracks 1, 4, 7, ...).
# Same layer geometry and gear ratio as FinFET_4T_SH; the closed tracks are a
# resource limit of the process (blocked_tracks), applied outside the rule
# registry so relax_rule cannot reopen them.
# Every library cell still routes, at a higher cost: a medium-difficulty
# process where placement has to work around the missing M1.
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
  blocked_tracks={"M1":{"every":3,"offset":1}}
CELL_NAME = INV_X1\
             NAND2_X1\
             NOR2_X1\
             AOI21_X1\
             OAI22_X1
