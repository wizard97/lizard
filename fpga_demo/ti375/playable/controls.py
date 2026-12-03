#!/usr/bin/env python3
"""Use a keyboard as the Ti375 Doom controller over the board USB UART."""

import argparse
import os
import termios
import tkinter as tk

BUTTONS = {
    "up": 0, "w": 0,
    "down": 1, "s": 1,
    "left": 2, "a": 2,
    "right": 3, "d": 3,
    "control_l": 4, "control_r": 4, "f": 4,
    "space": 5, "e": 5,
    "escape": 6,
    "return": 7,
}


def configure_uart(fd):
    old = termios.tcgetattr(fd)
    settings = termios.tcgetattr(fd)
    settings[:4] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0]
    settings[4:6] = [termios.B1000000, termios.B1000000]
    termios.tcsetattr(fd, termios.TCSANOW, settings)
    return old


class Keyboard:
    def __init__(self, window, fd):
        self.window = window
        self.fd = fd
        self.held = set()
        self.pending_release = {}
        self.mask = 0

    def send(self):
        mask = 0
        for key in self.held:
            mask |= 1 << BUTTONS[key]
        if mask != self.mask:
            os.write(self.fd, bytes([mask]))
            self.mask = mask

    def cancel_release(self, key):
        job = self.pending_release.pop(key, None)
        if job is not None:
            self.window.after_cancel(job)

    def press(self, event):
        key = event.keysym.lower()
        if key in BUTTONS:
            self.cancel_release(key)
            self.held.add(key)
            self.send()

    def release(self, event):
        key = event.keysym.lower()
        if key in self.held:
            self.cancel_release(key)
            # X11 auto-repeat can send release and press back to back.
            self.pending_release[key] = self.window.after_idle(self.finish_release, key)

    def finish_release(self, key):
        self.pending_release.pop(key, None)
        self.held.discard(key)
        self.send()

    def release_all(self, event=None):
        for key in tuple(self.pending_release):
            self.cancel_release(key)
        self.held.clear()
        self.send()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="/dev/ttyUSB2", help="Ti375 USB UART (default: /dev/ttyUSB2)")
    port = parser.parse_args().port

    window = tk.Tk()
    window.title("Ti375 Doom controls")
    tk.Label(window, justify="left", padx=24, pady=18, text=(
        "Keep this window focused while looking at the HDMI monitor.\n\n"
        "Arrows / WASD     Move and turn\n"
        "Ctrl / F                 Fire\n"
        "Space / E              Use / open doors\n"
        "Esc / Enter            Menu / select"
    )).pack()
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    except OSError as error:
        parser.exit(1, f"Could not open {port}: {error.strerror}\n")
    try:
        saved = configure_uart(fd)
        try:
            os.write(fd, b"\0")
            keyboard = Keyboard(window, fd)
            window.bind("<KeyPress>", keyboard.press)
            window.bind("<KeyRelease>", keyboard.release)
            window.bind("<FocusOut>", keyboard.release_all)
            window.mainloop()
        finally:
            os.write(fd, b"\0")
            termios.tcdrain(fd)
            termios.tcsetattr(fd, termios.TCSANOW, saved)
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
