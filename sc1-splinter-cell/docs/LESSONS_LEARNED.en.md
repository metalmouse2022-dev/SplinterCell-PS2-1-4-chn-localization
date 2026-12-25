# *Splinter Cell* (PS2 US) Localization Lessons Learned

[简体中文](汉化工程经验.md) | **English**

US disc `SLUS_206.52` v1.02. `v005` was confirmed working on real hardware by the user on 2026-11-26; verification scope is limited to what was reported. See [Progress & Versions](PROGRESS.en.md) for versions, translation stats, and build records.

## Invisible Fonts and Returning to the PS2 Browser

In `v002`, expanding the shared font atlas to `1024×512` caused loading to fall back to the PS2 browser (`OSDSYS`). Controlled testing showed that texture dimensions above `256` enter the native deferred-read path, where the linear stream advances only its logical cursor without consuming pixel bytes, misaligning subsequent fields. Forcing eager reads gets past object loading, but uploading `524,288` bytes at once equals `32,768` quadwords—exceeding the GIF IMAGE 15-bit count limit, wrapping the DMA count, and hanging the transfer wait.

`v003` repacked the atlas into seven `256×256` pages (`65,536` bytes / `4,096` quadwords each) on the native loading path. Menus and training radio dialogue became visible in isolated testing. Exact dimension thresholds and transfer limits should be verified per game; see the incident log `v003载入与菜单修复.md` (Chinese).

When debugging, compare a stock glyph, a working Chinese glyph, and a missing glyph in the same version and scene—checking character code, page index, UV, uploaded texture, CLUT, and alpha. If a menu item is selectable yet invisible, inspect rendering state, bindings, and text layers. For loading crashes, capture the fault state first, compare stream read offset against object boundaries, and verify texture upload units and limits.

`v004` renders 1,860 added glyphs across seven `256×256` pages using `Noto Sans SC Medium 12px` with 4-level coverage (including transparent). When adjusting glyphs, recheck all seven palettes, spacing, and original button icons. Judge sharpness on actual scaled output rather than raw atlas size.

## Text, Images, and Movies

Deduplicate English text by source string, maintain a local translation memory and glossary (not uploaded), and preserve control codes, format specifiers, and stock glyphs during reinjection. Redraw images within their original canvas and slot budgets, embedding the localization credit into titles. Keep original PSS video/audio streams untouched and drive soft subtitles by decoded frame count, shifting FNW news subtitles upward to clear the lower ticker. Interviews remain unsubtitled per user request. Always spot-check ASR output against the original audio, as music or SFX can hallucinate dialogue.

## Reusable Entry Points

- Font-loading fix: `tools/repair_sc1_loading.py`, `tools/sc1_font_pages256.py`; Noto atlas builder: `tools/build_sc1_noto12.py`. These target this project and its prior versions rather than acting as generic tools.
- Movie subtitle compiler and renderer: `tools/sc1_movie_tracks.py`, `tools/sc1_movie_player.py`, `tools/sc1_movie_player.S`. Rebuild order and dependencies are documented in [Progress & Versions](PROGRESS.en.md).
- Perform minimal spot checks using one missing glyph, one normal glyph, and one live scene. Keep offline readback, emulator display, and real-hardware feedback clearly separated.
