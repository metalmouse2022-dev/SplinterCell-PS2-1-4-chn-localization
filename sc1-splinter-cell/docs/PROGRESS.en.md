# PS2 US *Splinter Cell* Progress & Versions

[简体中文](汉化进度.md) | **English**

Base disc: `SLUS_206.52` v1.02, entered via the `English` option. Original CHD and output images are not uploaded.

| Version | Delivery & Verification |
| --- | --- |
| `v001` | 2026-11-26. Confirmed on real hardware by the user. Included memory-card font images, loading prompts, partial menus, and two training lines. SHA-256: `bfbc258de6db022b49154b65cbd6abaa723ff074aa4b81c14853bafe5852d370`. Exact tested levels were not itemized. |
| `v002` | 2026-11-26. Full text and mission plates passed offline readback, but loading fell back to PS2 `OSDSYS` (reproduced in isolated PCSX2). SHA-256: `a57dae4ec94a18b791763aaef66431e70a0a889dbd99c162deaf8ef7fa264cbe`. |
| `v003` | 2026-11-26. Repacked shared atlas into seven `256×256` pages, fixing loading crash and missing menu glyphs. Cold-booted in isolated PCSX2 through Chinese menus and normal memory-card load into training radio dialogue. SHA-256: `00b27b50297b837acb4c271c8578a75f405e32e210e73fb18d6b7d7eed549e05`. |
| `v004` | 2026-11-26. Switched in-game Chinese glyphs to `Noto Sans SC Medium 12px`. Cold-booted in isolated PCSX2 to main menu and loaded training level with Lambert radio dialogue. SHA-256: `22c8b7f0758a7d775e38401f94c66f1efa94d4a672a9e9cb0960ec5ba08adc8e`. |
| `v005` | 2026-11-26. Added 320 Simplified Chinese soft subtitles across 19 movies on top of `v004`. Full offline readback passed; confirmed on real hardware by the user (exact playtest scope not itemized). SHA-256: `e515ee66c6e7cf060b7cda9438437edbfa51509a0e837a063018cf3a5334db94`. |

`v005` covers 17 voiced movies plus the silent opening briefing and Langley HQ title card (306 dialogue cues + 14 on-screen titles). Four developer interviews are left untouched per user request. Subtitles render on decoded frames using `24px Noto Sans SC Medium` white-on-black-outline, with FNW news subtitles shifted up to clear the lower broadcast bar.

All 69 original PSS files, the subtitle directory and glyph table, cold-boot code, and level-reload code were read back from the output ISO. Subtitle draw instructions were executed offline to verify the first cue of all 19 movies pixel-by-pixel. Disc size remains `2,835,382,272` bytes (same as `v004`). Rebuilding requires `v004` as base: run `python tools/sc1_movie_audio.py --inventory-only` to verify movie inventory, then `python tools/build_sc1_movies.py`.

`v004` keeps seven `256×256` atlas pages. 1,860 Chinese and punctuation glyphs use 4-level coverage including transparency, while 1,792 stock glyph slots and button icons were read back individually. The compressed shared font stream is `324,672` bytes (original slot `324,794` bytes). Rebuild command: `python tools/build_sc1_noto12.py`.

For the `v002`→`v003` root-cause writeup, see `v003载入与菜单修复.md` (Chinese).

## `v002` Coverage & Audit

- 57 unique English INT files contain 3,538 display fields → 2,251 deduplicated strings (2,018 translated, 233 kept verbatim for model numbers, dates, IDs, placeholders, and dev fields). Level reuse yields 39,783 write locations on disc.
- 7 game fonts share 1,860 added glyphs. Builds verify English button tokens, format specifiers, and double-byte fallbacks; both executable load paths share the new glyph renderer.
- 43 menu/level LIN packages keep their original offsets; expanded `COMMON.LIN` sits after the original compressed payload of `3_2_1A.LIN`. All 301 members of the final IMG pass bounds and overlap checks.
- Localized images include 42 pairs of sharp/blurred loading cards, 11 debriefing plates, memory-card and controller prompts, plus localized main/training/menu title plates (`metalmouse汉化` credit) and the `64×8` HUD logo.
- Full readback verified decompressed digests of 44 LINs, 152 image writes, both executables, ISO9660/UDF directories, and whole-disc SHA-256.
