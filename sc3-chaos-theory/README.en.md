# SC3 *Splinter Cell: Chaos Theory* (PS2 US `SLUS-21137`)

[简体中文](README.md) | **English**

Final build: `v006` (English-slot single-player full text + 160 loading cards & 3 titles + 310 soft subtitles across 22 movies). Back to [Repository Overview](../README.en.md).

## Core Docs & Debugging Log Index

- [Lessons Learned](docs/LESSONS_LEARNED.en.md) ([简体中文](docs/汉化经验总结.md))
- Menu & Lighthouse pilot — [v001菜单与灯塔小样.md (Chinese)](docs/v001菜单与灯塔小样.md)
- Full text build — [v002全量文本.md (Chinese)](docs/v002全量文本.md)
- Launcher garbled font & solo loading crash — [v003启动乱码与单人Loading.md (Chinese)](docs/v003启动乱码与单人Loading.md)
- Launcher glyph spacing & compact solo font — [v004启动字距与单人小字库.md (Chinese)](docs/v004启动字距与单人小字库.md)
- Solo mission cards & title art — [v005单人图片与标题.md (Chinese)](docs/v005单人图片与标题.md)
- Solo movie soft subtitles — [v006单人视频字幕.md (Chinese)](docs/v006单人视频字幕.md)

## Final Toolchain (`tools/`, 26 files)

| Modules | Responsibility |
| --- | --- |
| `build_sc3_pilot.py` / `sc3_pilot_resources.py` / `sc3_lin_compression.py` / `sc3_inventory.py` / `sc3_prepare.py` / `sc3_review.py` / `sc3_text_id.py` / `sc3_api_drafts.py` | Disc reading, inventory, text IDs & compression helpers |
| `build_sc3_full.py` / `sc3_full_font.py` / `sc3_full_lin.py` / `sc3_magma_font.py` / `sc3_texture_catalog.py` | Full text & Magma font reinjection |
| `sc3_startup.py` / `sc3_startup_fixed.py` / `sc3_startup_spacing.py` | Uniform `14px` launcher row scan (29 → 213 glyphs) & `+2px` advance patch |
| `build_sc3_v004.py` / `sc3_compact_solo.py` | Shares expanded Prototype font across solo UI, restores Bios, contiguous codepoints |
| `build_sc3_artwork.py` / `sc3_image_assets.py` | In-place repaint of 160 loading cards & 3 title plates |
| `sc3_movie_audio.py` / `sc3_movie_drafts.py` / `sc3_movie_frame.py` / `sc3_movie_renderer.py` / `sc3_training_movie.py` / `build_sc3_movie_iso.py` | Ports SC4 soft-subtitle engine to 13 cutscenes + 9 training videos (310 cues) |

## Incremental Build Order (requires user-supplied discs, fonts & corpora)

1. `py -3.12 -B tools/build_sc3_full.py` → builds `v002`
2. `py -3.12 -B tools/build_sc3_v004.py` → builds `v004`
3. `py -3.12 -B tools/build_sc3_artwork.py` → builds `v005`
4. `py -3.12 -B tools/build_sc3_movie_iso.py --output build/SC3_US_zhCN_v006_rebuild.iso` → builds `v006`

Cross-game dependencies: reuses LIN/UMD readers, image helpers, and soft-subtitle layout modules from sibling `../sc4-double-agent/tools`.
