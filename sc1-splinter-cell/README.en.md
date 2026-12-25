# SC1 *Splinter Cell* (PS2 US `SLUS-20652` v1.02)

[简体中文](README.md) | **English**

Final build: `v005` (full English-slot text + briefing/title plates + Noto Sans SC 12px font + 320 soft subtitles across 19 movies). Back to [Repository Overview](../README.en.md).

## Core Documentation

- [Lessons Learned](docs/LESSONS_LEARNED.en.md) ([简体中文](docs/汉化工程经验.md))
- [Progress & Versions](docs/PROGRESS.en.md) ([简体中文](docs/汉化进度.md))
- `v003` Loading & Menu Fix Incident Log — [v003载入与菜单修复.md (Chinese)](docs/v003载入与菜单修复.md)

## Final Toolchain (`tools/`, 28 files)

| Modules | Responsibility |
| --- | --- |
| `build_sc1.py` / `sc1_full.py` / `sc1_repack.py` / `sc1_disc.py` | Full text, image, and LIN/IMG repack entry points |
| `sc1_text.py` / `sc1_text_prepare.py` / `sc1_text_review.py` / `sc1_merge.py` / `sc1_drafts.py` | English INT extraction, deduplication, glossary & draft merging |
| `sc1_font.py` / `sc1_font_pack.py` / `sc1_font_wide.py` / `sc1_wide.py` / `sc1_font_pages256.py` | 7-font encoding, wide-char drawing, and `7×256×256` atlas paging |
| `repair_sc1_loading.py` / `build_sc1_noto12.py` | `v002→v003` loading fix and `v003→v004` Noto Sans SC 12px swap |
| `sc1_startup.py` / `sc1_art_title.py` / `sc1_brief_art.py` / `sc1_control_art.py` | Memory-card/loading bitmaps, metallic title logo, briefing & controller cards |
| `sc1_movie_audio.py` / `sc1_movie_drafts.py` / `sc1_movie_tracks.py` / `sc1_movie_player.py` / `sc1_movie_player.S` / `build_sc1_movies.py` / `sc1_movie_preview.py` / `verify_sc1_movie_player.py` | PSS inventory, soft-subtitle compilation, MIPS decode-frame hooks & offline pixel verification |

> Excluded exploratory scripts: `sc1_font_eager.py`, `sc1_font_ordered.py`.

## Incremental Build Order (requires user-supplied disc, fonts & corpora)

1. `python tools/build_sc1.py` → builds `v002`
2. `python tools/repair_sc1_loading.py` → `v002 → v003` (seven `256×256` shared font pages)
3. `python tools/build_sc1_noto12.py` → `v003 → v004` (Noto Sans SC Medium 12px via `SC_FONT_NOTO`)
4. `python tools/sc1_movie_audio.py --inventory-only` → verifies the 69 stock PSS files
5. `python tools/build_sc1_movies.py` → `v004 → v005` (320 soft subtitles across 19 movies)

Cross-game dependencies: imports from sibling `../sc2-pandora-tomorrow/tools` (`sc2_disc`, `sc2_gamefont`) and `../sc4-double-agent/tools` (`scda_hybrid_renderer`, `scda_movie_cue_data`).
