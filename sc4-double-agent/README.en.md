# SC4 *Splinter Cell: Double Agent* (PS2 US `SLUS-21356`)

[简体中文](README.md) | **English**

Final build: `v014` (full English-slot text + title/briefing art + dual-face `4bpp` font + 280 soft subtitles across 25 movies). This folder also serves as the shared container-I/O, layout, and macroblock foundation imported by SC1, SC2, and SC3. Back to [Repository Overview](../README.en.md).

## Core Docs & Debugging Log Index

- [Lessons Learned](docs/LESSONS_LEARNED.en.md) ([简体中文](docs/汉化经验总结.md))
- **Survey & Capacity Probes (Chinese)**:
  - Scope & font survey — [汉化范围与字库调查.md (Chinese)](docs/汉化范围与字库调查.md)
  - English inventory & pilot translation — [英文文本盘点与试译v001.md (Chinese)](docs/英文文本盘点与试译v001.md)
  - `OFF_LINS` repack probe — [OFF_LINS回封小样v001.md (Chinese)](docs/OFF_LINS回封小样v001.md)
  - Font repack probe — [字库回封小样v001.md (Chinese)](docs/字库回封小样v001.md)
  - Atlas ceiling probe — [字库扩容上限小样v001.md (Chinese)](docs/字库扩容上限小样v001.md)
  - 2,500-glyph capacity test ISO — [2500字容量实测镜像v001.md (Chinese)](docs/2500字容量实测镜像v001.md)
- **Text, Font & Image Iterations (Chinese)**:
  - Black-screen investigation (`v001`) — [v001黑屏现场排查.md (Chinese)](docs/v001黑屏现场排查.md)
  - Small-atlas control (`v002`) — [v002小字库黑屏对照.md (Chinese)](docs/v002小字库黑屏对照.md)
  - Blank Chinese font binding fix (`v003`) — [v003中文空白字体绑定对照.md (Chinese)](docs/v003中文空白字体绑定对照.md)
  - Iceland first-segment test (`v004`) — [v004冰岛首段中文试测.md (Chinese)](docs/v004冰岛首段中文试测.md)
  - Full text test (`v005`) — [v005全量文本试测.md (Chinese)](docs/v005全量文本试测.md)
  - 4-page 12px probe (`v006`) — [v006原生12px四页试测.md (Chinese)](docs/v006原生12px四页试测.md)
  - Trimmed 12px glyphs (`v007`) — [v007原生12px裁边试测.md (Chinese)](docs/v007原生12px裁边试测.md)
  - Title & mission art (`v008`) — [v008图片与标题试测.md (Chinese)](docs/v008图片与标题试测.md)
  - Noto Sans SC 12px (`v009`) — [v009原生12px思源黑体试测.md (Chinese)](docs/v009原生12px思源黑体试测.md)
  - Scale-aware dual-face CLUT font (`v010`) — [v010按绘字比例切换字体.md (Chinese)](docs/v010按绘字比例切换字体.md)
- **Movie Soft-Subtitle Iterations (Chinese)**:
  - Iceland soft-subtitle probe (`v011`) — [v011冰岛影片软字幕试测.md (Chinese)](docs/v011冰岛影片软字幕试测.md)
  - Iceland playback control (`v012`) — [v012冰岛影片播放对照.md (Chinese)](docs/v012冰岛影片播放对照.md)
  - Custom memory-pool boundary fix (`v013`) — [v013影片启动内存池修复.md (Chinese)](docs/v013影片启动内存池修复.md)
  - Full movie soft subtitles (`v014`) — [v014全量影片软字幕.md (Chinese)](docs/v014全量影片软字幕.md)

## Final Toolchain (`tools/`, 28 files)

| Modules | Responsibility |
| --- | --- |
| `inspect_scda_resources.py` / `scan_scda_english.py` / `prepare_scda_translation.py` / `merge_scda_translation.py` / `repack_scda_off_lins.py` | UMD/LIN/LOC inspection, English scan, merge & repack |
| `build_scda_playtest_iso.py` / `build_scda_font_capacity.py` / `build_scda_glyph_probe.py` / `build_scda_small_font_control.py` / `build_scda_title_binding_control.py` / `build_scda_trimmed_font_probe.py` / `build_scda_noto_font_iso.py` | Base builders & font-encoding modules imported by final SC4 and SC3 scripts |
| `scda_full_loc.py` / `scda_startup_text.py` / `scda_mgm_font_pages.py` / `build_scda_full_text_iso.py` | `v005` full text & per-level glyph packing |
| `scda_logo_art.py` / `build_scda_image_iso.py` | `v008` title logos, briefing cards & block-level embedded logo repack |
| `scda_hybrid_font.py` / `scda_hybrid_renderer.py` / `build_scda_hybrid_font_iso.py` | `v010` 3-page `4bpp` dual-CLUT font (Fusion Pixel at 1:1 / Noto Sans SC when scaled) |
| `extract_scda_movie_voice.py` / `transcribe_scda_movies.py` / `scda_movie_subtitles.py` / `scda_movie_cue_data.py` / `scda_full_movie_renderer.py` / `verify_scda_movie_hooks.py` / `build_scda_full_movie_iso.py` | `v014` audio extractor, `16×16` RGBA32 macroblock soft subtitles, 855 shared glyph masks, allocator fix & verification |

> Excluded exploratory scripts: `build_scda_iceland_probe.py`, `build_scda_movie_subtitle_probe.py`, `build_scda_native_font_iso.py`, `check_scda_pilot.py`, `scda_ocr_screens.ps1`.

## Key CLI Examples

```powershell
# Extract an English audio track to 16 kHz mono WAV
python tools/extract_scda_movie_voice.py <ISO> <movie.int> <out.wav>

# Build v014 full soft-subtitle ISO from v013 base + cues directory + Noto TTF
python tools/build_scda_full_movie_iso.py <v013_iso> <cues_dir> <noto_ttf> <out_iso> <report_json>
```
