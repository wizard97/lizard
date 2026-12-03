#!/usr/bin/env python3
"""Stream the game and WAD to verified LPDDR over the board's USB UART."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import struct
import sys
import termios
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from fpga_demo.ecp5.playable.flash_image import APP_BYTES, WAD_BYTES, WAD_SHA256


def receive(fd, timeout):
    if select.select([fd], [], [], timeout)[0]:
        return os.read(fd, 1)
    return b""


def open_uart(port):
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    settings = termios.tcgetattr(fd)
    settings[:4] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0]
    settings[4:6] = [termios.B1000000, termios.B1000000]
    settings[6][termios.VMIN] = 1
    settings[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, settings)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def pad(data):
    return data + bytes(-len(data) % 64)


def read_payload(game_path, wad_path):
    game = game_path.read_bytes()
    wad = wad_path.read_bytes()
    if not game or len(game) > APP_BYTES:
        raise ValueError("game.bin must contain 1 byte to 512 KiB")
    wad_hash = hashlib.sha256(wad).hexdigest()
    if len(wad) != WAD_BYTES or wad_hash != WAD_SHA256:
        raise ValueError("Expected the shareware doom1.wad used by the Lizard demo")
    manifest = {
        "game_bytes": len(game),
        "game_sha256": hashlib.sha256(game).hexdigest(),
        "wad_bytes": len(wad),
        "wad_sha256": wad_hash,
    }
    return manifest, pad(game) + pad(wad)


def load(port, payload):
    fd = open_uart(port)
    try:
        print(f"Waiting for LPDDR training and serial handshake on {port}", flush=True)
        for _ in range(20):
            os.write(fd, b"\xa5")
            status = receive(fd, 0.5)
            if status == b"R":
                break
            if status:
                raise RuntimeError(f"Unexpected setup status {status!r}")
        else:
            raise RuntimeError("No reply from the trained-memory loader")
        checksum = zlib.crc32(payload)
        print(f"FPGA ready, sending {len(payload):,} bytes and CRC32 {checksum:08x}", flush=True)
        stream = memoryview(payload + struct.pack("<I", checksum))
        offset = 0
        while offset < len(stream):
            readable, writable, _ = select.select([fd], [fd], [], 3)
            if readable:
                status = os.read(fd, 1)
                if status == b"E":
                    raise RuntimeError(f"Loader reported a memory or serial error after {offset:,} bytes")
                raise RuntimeError(f"Unexpected upload status {status!r}")
            if not writable:
                raise RuntimeError("UART write timed out")
            sent = os.write(fd, stream[offset:offset+4096])
            offset += sent
            if offset // (1024 * 1024) != (offset - sent) // (1024 * 1024):
                print(f"Queued {offset:,} bytes", flush=True)
        status = receive(fd, 8)
        if status != b"O":
            raise RuntimeError(f"FPGA did not verify the payload, status {status!r}")
        print("Verified serial CRC and LPDDR write/readback for every line", flush=True)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            status = receive(fd, 0.5)
            if status == b"D":
                print("Doom initialized on Lizard", flush=True)
            elif status == b"F":
                print("The first Doom frame switched to HDMI scanout", flush=True)
                return
            elif status == b"T":
                raise RuntimeError("Doom or the RV64 core trapped during startup")
        raise RuntimeError("No Doom frame published within 45 seconds")
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--wad", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest, payload = read_payload(args.game, args.wad)
        if manifest != json.loads(args.manifest.read_text()):
            parser.error("The guest and WAD must match those used to build the bitstream")
        load(args.port, payload)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
