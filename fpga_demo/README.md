# Lizard FPGA demos

| Target | Build |
|---|---|
| [Colorlight i9 v7.2 (ECP5)](ecp5/README.md) | Playable Doom with SDRAM, SPI boot, buttons, framebuffer DMA and DVI-over-HDMI |
| [Efinix Ti375C529](ti375/README.md) | Core and banked-cache timing harness with a programming image and RTL simulation |

Each directory generates the core from this checkout and has its own
`make bitstream` and `make sim` targets.
