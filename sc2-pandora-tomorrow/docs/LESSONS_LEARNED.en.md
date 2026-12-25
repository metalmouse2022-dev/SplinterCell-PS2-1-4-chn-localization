# *Splinter Cell: Pandora Tomorrow* (PS2 US) Localization Lessons Learned

[简体中文](汉化经验总结.md) | **English**

US disc `SLUS-20958`, covering the `English` single-player campaign and shared launcher UI. `v008` contains 2,545 deduplicated strings, mission/title plates, and 108 Simplified Chinese soft subtitles across 15 movies. On 2026-11-26 the user confirmed `v008` passed on real hardware (exact levels and movies were not itemized). Translation corpora and subtitle timelines are not uploaded.

## Font Rendering & Flicker

- A working start menu does not guarantee single-player font pages work. When glyphs flicker into black blocks, compare normal and broken glyphs on the same screen—checking codepoints, page index, UVs, decompressed atlas, and CLUT—and preserve the savestate and screenshot.
- In `v004`, the flickering characters came from a second `512×512` indexed atlas. In one real transfer sequence, the first `256 KiB` atlas overwrote the second atlas's VRAM CLUT. `v007` keeps the font in RAM and renders using native `256×256` (`64 KiB`) texture pages with distinct cache keys. The memory-card prompt remained stable over a 22-second emulator sample, and the user confirmed `v007` passed on hardware. See `v007字库压缩块修复.md` (Chinese).
- Chinese encoding must cover lookup, width measurement, line wrapping, and draw paths. Verify glyph bounds, stock ASCII, and controller icons in the final atlas. Always inspect actual uploaded pages and CLUTs rather than relying solely on offline previews.

## Loading & Compression

In `v003`, selecting Single Player jumped into zeroed memory. Live inspection confirmed the extra ELF load segment was never loaded; `v004` copies the code from the main segment at startup, flushes caches, and resumes stock initialization. Offline fixtures that eagerly load all ELF segments miss this bug. See `v004开始游戏跳转异常.md` (Chinese).

`v005` and `v006` hung or faulted during single-player loading. Single-variable isolation showed `v006`'s `COMMON.LIN` failed even inside `v004`: two outer compressed blocks were `16,395` and `16,379` bytes, exceeding the loader's `16 KiB` input budget. `v007` reordered inner data to bring the largest outer block down to `12,676` bytes, restoring boot and passing real hardware.

Always check container size, compressed block size, decompressed length, and runtime allocation separately. Change one variable at a time against a known-good build.

## Images & Movies

Reinject textures into original slots while verifying both decoded pixels, parent compressed stream, and stored size. Keep title credits visually aligned with stock palettes. `v008` uses SC1's PSS decode-frame soft-subtitle pipeline with `24px Noto Sans SC`, preserving original video/audio bytes and placing news subtitles in the lower letterbox below the scrolling ticker. Both intro and embassy subtitles were verified live in isolated PCSX2; skipping a movie cleanly transitions to mission briefing with no lingering cue. See `v008影片中文字幕.md` (Chinese).

## Tools & Recovery

Core scripts live in `tools/`: `sc2_font_pages.py` handles paging, `build_sc2_v007.py` enforces outer block size, `sc2_movie_player.py` / `build_sc2_movies.py` handle soft subtitles, and `check_sc2_font_pages.py` / `check_sc2_movies.py` run offline checks.

Rebuilding `v008` requires a local `v007` disc image plus sibling `sc1-splinter-cell` and `sc4-double-agent` tools; full rebuilds additionally require the stock US disc and historical corpora. Verify paths and hashes before running build scripts.
