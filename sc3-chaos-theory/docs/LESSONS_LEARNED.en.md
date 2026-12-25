# *Splinter Cell: Chaos Theory* (PS2 US) Localization Lessons Learned

[简体中文](汉化经验总结.md) | **English**

US disc `SLUS_211.37`, single-player mode via the `English` option. On 2026-11-24 the user confirmed `v006` passed on real hardware. Copyright and memory-card prompts are rendered by the launcher, while single-player uses a separate font set loaded by `SC3_OFF.ELF`. Collect evidence from whichever executable owns the screen. See `v006单人视频字幕.md` (Chinese).

Stock discs, intermediate images, build reports, savestates, and translation files are not uploaded; build scripts check `build/` and `backup/build/` for required `v004`/`v005` base images.

## Broken Launcher Glyphs: Count What the Game Actually Registers

In `v002`, the atlas round-tripped cleanly through our builder, yet the copyright screen showed garbled letters. The launcher measures row stride from the first row's separator markers, steps uniformly for subsequent rows, and collects glyphs by column markers. Because both our builder and old validator accepted unequal row heights, they missed the mismatch: only 29 of 213 glyphs were registered by the game's scanner.

`v003` normalized all 9 rows to a uniform `14px` stride and reordered the code table in scan order, registering all 213 glyphs cleanly. Check via `game_rectangles(lbf, table)` in `tools/sc3_startup_fixed.py`. See `v003启动乱码与单人Loading.md` (Chinese).

## Readable Yet Cramped: Separate Advance Width from Glyph Width

The launcher stored `trimmed_width - 1` into its width table and reused it for both centering and rendering. `v004` changed the advance step to `glyph_width + 2px` while keeping foreground and shadow draw widths at the true glyph width, so extra space appears strictly between characters. `space_launcher(exe, lbf)` in `tools/sc3_startup_spacing.py` applies the patch; line 1 offline layout measures 219 native pixels wide and passed on hardware.

## Single-Player Loading Hang: Record Errors vs. Memory Budget

| Test | Observation | What It Proves |
| --- | --- | --- |
| `v002`, slot 1 | Log entered solo executable; failed allocation wrote to NULL at `0x101410` with Prototype atlas on stack. | Investigate font loading first (exact failing allocation size unknown post-crash). |
| `v003`, slot 2 | One `65,536`-byte atlas still carried a stale `2,131`-byte export record. Fixing texture length, mip end, catalog, and LIN size still hung at the same point. | The record bug was real, yet runtime loading constraints remained. |
| `v004`, hardware pass | Kept `12px` glyphs, shared expanded Prototype font across solo UI widgets, restored Bios to stock size, and packed Chinese into contiguous internal codepoints (`80,415` → `44,575` byte table; three `32,768`-byte pages). | This footprint passes the loading gate (exact individual hard limits not isolated). |

See `v004启动字距与单人小字库.md` (Chinese) and `tools/sc3_compact_solo.py`.

## Text, Images, and Movies

- Deduplicate text by English value and context while recording all occurrences. Reuses `sc4-double-agent` LIN/UMD readers, but uses SC3's own LOC, texture layout, and bindings.
- `v005` replaced 160 mission loading cards and 3 titles in place, preserving native pixel formats, palettes, and slot lengths while verifying DEFLATE budgets (`v005单人图片与标题.md`, Chinese).
- `v006` ports SC4's decode-frame soft-subtitle engine to SC3's player, English audio track, and frame rates (`~29.97 fps` cutscenes at `24px`, `15 fps` training videos at `19px`), covering 13 cutscenes + 9 training videos (310 cues). Training English placeholder text is hidden only when a matching English movie plays. Trailers are skipped per user request (`v006单人视频字幕.md`, Chinese).
