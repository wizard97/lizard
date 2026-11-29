"""Assemble the i9 configuration, RV64 guest, and user-supplied IWAD."""
import argparse
import hashlib
from pathlib import Path

FLASH_BYTES = 0x800000
APP_FLASH = 0x100000
APP_BYTES = 0x80000
WAD_FLASH = 0x200000
WAD_BYTES = 4196020
WAD_SHA256 = "1d7d43be501e67d927e415e0b8f3e29c3bf33075e859721816f652a526cac771"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bitstream", type=Path, help="pass /dev/null for simulation")
    parser.add_argument("guest", type=Path)
    parser.add_argument("wad", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    bitstream = args.bitstream.read_bytes()
    if bitstream:
        # Raw flash starts with the ECP5 command stream. The .bit file also
        # contains an ASCII part comment used by JTAG programming tools.
        preamble = bitstream.find(b"\xff\xff\xff\xbd\xb3")
        if not bitstream.startswith(b"\xff\x00Part: LFE5U-45F-6CABGA381\x00") or preamble < 0:
            parser.error("expected an ecppack bitstream for LFE5U-45F-6CABGA381")
        bitstream = bitstream[preamble:]
    guest = args.guest.read_bytes()
    wad = args.wad.read_bytes()
    if len(bitstream) > APP_FLASH:
        parser.error("configuration overlaps the guest slot")
    if not guest or len(guest) > APP_BYTES:
        parser.error("guest must contain 1 byte to 512 KiB")
    if len(wad) != WAD_BYTES or hashlib.sha256(wad).hexdigest() != WAD_SHA256:
        parser.error("expected the same doom1.wad revision used by benchmark.sh")

    image = bytearray(b"\xff") * FLASH_BYTES
    image[:len(bitstream)] = bitstream
    image[APP_FLASH:APP_FLASH + APP_BYTES] = guest.ljust(APP_BYTES, b"\0")
    image[WAD_FLASH:WAD_FLASH + len(wad)] = wad
    args.output.write_bytes(image)


if __name__ == "__main__":
    main()
