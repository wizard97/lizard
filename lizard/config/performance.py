"""Single-issue core profiles from the ECP5 timing sweep."""

from lizard.bitutil import clog2
from lizard.config import general


# Keep queue and predictor sizing together so a build can reproduce the
# combination that was routed. Cache sizes and clocks belong to the board.
_PROFILES = {
    33: {
        'NUM_ISSUE_SLOTS': 6,
        'NUM_MEM_ISSUE_SLOTS': 4,
        'ROB_SIZE': 16,
        'PREG_COUNT': 48,
        'STORE_QUEUE_SIZE': 16,
        'STORE_CREDITS': 4,
        'LATE_ISSUE_KILL': False,
        'BTB_INDEX_BITS': 9,
        'DIRECTION_INDEX_BITS': 9,
        'RAS_SNAPSHOT_BITS': 6,
    },
    35: {
        'NUM_ISSUE_SLOTS': 6,
        'NUM_MEM_ISSUE_SLOTS': 3,
        'ROB_SIZE': 8,
        'PREG_COUNT': 40,
        'STORE_QUEUE_SIZE': 8,
        'STORE_CREDITS': 2,
        'LATE_ISSUE_KILL': True,
        'BTB_INDEX_BITS': 7,
        'DIRECTION_INDEX_BITS': 8,
        'RAS_SNAPSHOT_BITS': 4,
    },
}


def profile_settings(clock_mhz):
  """Return a copy of the core settings for a supported board clock."""
  settings = dict(
      NATIVE_CORE=True, COMPACT_ISSUE=True, ADDRESS_PIPE=False,
      ENABLE_BTB=1, MAX_SPEC_DEPTH=2, LOAD_SLOTS=2, MUL_NSTAGES=2,
      HISTORY_BITS=2, HISTORY_CAPTURE_BITS=5, RAS_DEPTH=4)
  settings.update(_PROFILES[clock_mhz])
  return settings


def configure_performance(clock_mhz):
  """Apply a profile before importing the RTL modules that capture widths."""
  settings = profile_settings(clock_mhz)
  for name, value in settings.items():
    setattr(general, name, value)
  general.PREG_IDX_NBITS = clog2(general.PREG_COUNT)
  general.ROB_IDX_NBITS = general.INST_IDX_NBITS = clog2(general.ROB_SIZE)
  general.STORE_IDX_NBITS = clog2(general.STORE_QUEUE_SIZE)
  general.SPEC_IDX_NBITS = clog2(general.MAX_SPEC_DEPTH)
  general.SPEC_MASK_NBITS = general.MAX_SPEC_DEPTH
