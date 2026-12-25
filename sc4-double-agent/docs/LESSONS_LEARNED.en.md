# *Splinter Cell: Double Agent* (PS2 US) Localization Lessons Learned

[简体中文](汉化经验总结.md) | **English**

US disc `SLUS-21356`, loading Simplified Chinese via the `English` entry. The Korean patch was used strictly as a reference for coverage scope, asset locations, and font bindings. `v005` full text, `v010` dual-face font, and `v013` Iceland soft subtitles were verified by the user on hardware; `v014` full movie soft subtitles passed offline readback and were confirmed working on hardware by the user.

## Scope & Text Reinjection

Unlike Japanese games where English UI can often stay intact, `Training Videos` here must be localized. Extract display strings while preserving keys, control codes, and intentional model designations. Deduplicate by mission, speaker, and UI action while keeping occurrence mappings. US English audio is the authoritative source for movie cues; Korean edit timing only helps locate scenes.

`v005` folded 6,601 non-empty slots into 4,646 unique strings (3,932 translated). English LOC shares packages with other languages, so modify only the selected language; startup prompts use a separate font table. For in-place images, always check parent-package compressed size: `v008` replaces titles, loading briefings, and informative prompts under original palettes, recompressing only the blocks covering the embedded menu logo. See `v005全量文本试测.md` and `v008图片与标题试测.md` (Chinese).

## Atlas Expansion & Dual-Face Selection

1. **Per-level glyph sets.** `v005` packs only the glyphs needed by each of the 39 LINs (at most 1,413 added codepoints plus 224 stock glyphs). A `10px` bitmap with `12px` advance does not imply stretching.
2. **Use all three stock pages first.** `v007` trims `12px` glyphs to their ink bounding box and writes crop offsets back into placement metrics while protecting stock UV borders. The fourth page in `v006` passed offline readback yet black-screened on hardware (root cause undetermined).
3. **Multiplex two faces into one texel via two CLUTs.** `v010` encodes new glyphs in three `256×256` 4-bit indexed pages as `bitmap_bit | (grayscale_level << 1)`. Indices `0–7` decode to either binary Fusion Pixel or 4-level Noto Sans SC; `8–15` preserve stock grayscale glyphs. Both faces share codepoints, UVs, and advances.
4. **Select face by actual draw scale.** Batches drawn at exact `1:1` on both axes use Fusion Pixel `12px`; scaled batches use Noto Sans SC Medium `12px`. Startup prompts always use Fusion. CLUTs are submitted with the canvas texture binding and cleared at batch end so other materials are unaffected. See `v010按绘字比例切换字体.md` (Chinese).

## Soft Subtitles Over Original Movies

- **Check existing captions first.** 139 training descriptions in the menu package were already localized. New soft subtitles cover 21 cutscenes, 3 ending newscasts, and the shared bumper (280 cues total), leaving music and unconfirmed lines blank.
- **Bind clock to the live player object.** Match by movie name and English audio track; derive time from 1-based frame index via `(frame - 1) / fps`. Half-open frame intervals prevent carry-over; closing a movie clears the active binding.
- **Render before texture upload.** Video frames use `16×16` RGBA32 macroblocks. Map screen coordinates into macroblock offsets, draw white text with black outline, and pass into the stock upload call (`24px` for `640×336` cutscenes, `16px` for `368×208` news).
- **Compile shared glyph masks.** Instead of pre-baked pixel runs per cue (as in the Iceland probe), `v014` shares 855 2-bit glyph masks across 280 cues in `185,424` bytes while leaving original video/audio byte-identical. See `v014全量影片软字幕.md` (Chinese).

## Key Fault Convergence

| Symptom | Discriminating Evidence & Fix |
| --- | --- |
| `v001` large-atlas black screen | Savestate read all indices cleanly; PC waited on VBlank (`0x00951688`). Narrowed via smaller-atlas control on the same base disc (`v001黑屏现场排查.md`, Chinese). |
| Menus enter, English shows, Chinese blank | Widgets bound `Title_18` while only `Text Regular 18` was expanded. Fixing the binding restored Chinese immediately (`v003中文空白字体绑定对照.md`, Chinese). |
| Locally blurry menu text | Nearest-neighbor menu path still showed scaling artifacts—solved via scale-aware dual-face CLUT switching. |
| Crash / misaligned jump before movie playback | Game's custom memory pool started inside the subtitle segment. `v013` unified load-segment end, system heap, libc heap end, and custom allocator start (`0x9B4000` / `0x9B5000`); Iceland passed on hardware (`v013影片启动内存池修复.md`, Chinese). |

## Tool Entry Points

- Full text build: `tools/build_scda_full_text_iso.py`
- Dual-face font build: `tools/scda_hybrid_font.py`, `tools/scda_hybrid_renderer.py`, `tools/build_scda_hybrid_font_iso.py`
- English audio extractor: `tools/extract_scda_movie_voice.py <ISO> <movie.int> <out.wav>` (16 kHz mono via FFmpeg)
- Full soft-subtitle repack (`v014`): `tools/build_scda_full_movie_iso.py <v013_iso> <cues_dir> <noto_ttf> <out_iso> <report_json>` (uses `tools/scda_movie_cue_data.py`, `tools/scda_full_movie_renderer.py`, `tools/verify_scda_movie_hooks.py`).
