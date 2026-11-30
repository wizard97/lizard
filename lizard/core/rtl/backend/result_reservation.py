from lizard.config.general import DEFAULT_PREG_IDX_NBITS
from lizard.util.rtl.method import MethodSpec


def ReserveResultMethod(preg_nbits=DEFAULT_PREG_IDX_NBITS):
  return MethodSpec(
      'reserve_result',
      args={'tag': preg_nbits, 'dst_valid': 1},
      rets=None,
      call=True,
      rdy=True,
  )
