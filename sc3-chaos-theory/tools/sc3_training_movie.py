"""Suppress the original TODO description while an English subtitle track is active."""
import struct


SITE = 0x59BA48
LOOP = 0x59BADC
RETURN = 0x59BAE8
DELAY_SLOT = 0x0000282D  # move a1, zero (daddu)


def training_patch(original: bytes, state: int, bridge: int):
    """Return the original-site edit and the code to place in the renderer's padding."""
    # The training page clears L_infos before loading the native description count.
    # STATE holds the player pointer only for registered English-language movies.
    # v0 is scratch here: the original loop overwrites it in its first instruction.
    def jump(address):
        return 0x08000000 | (address >> 2)

    expected = 0x10000000 | ((LOOP - (SITE + 4)) // 4)
    if struct.unpack_from('<2I', original, SITE - 0xfff80) != (expected, DELAY_SLOT):
        raise ValueError('Unexpected training description loop or delay slot')
    high = ((state + 0x8000) >> 16) & 0xffff
    guard = struct.pack('<8I',
                        0x3c020000 | high,                   # lui v0, %hi(STATE)
                        0x8c420000 | (state & 0xffff),         # lw v0, %lo(STATE)(v0)
                        0x10400003,                          # beq v0, zero, original_loop
                        0, jump(RETURN), 0, jump(LOOP), 0)
    return SITE, jump(bridge), guard
