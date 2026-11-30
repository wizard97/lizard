from lizard.config.general import PREG_IDX_NBITS
from lizard.util.rtl.method import MethodSpec


def ReserveResultMethod():
  return MethodSpec(
      'reserve_result',
      args={'tag': PREG_IDX_NBITS, 'dst_valid': 1},
      rets=None,
      call=True,
      rdy=True,
  )
