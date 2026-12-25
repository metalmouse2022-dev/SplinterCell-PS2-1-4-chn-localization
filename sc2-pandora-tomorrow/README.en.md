# SC2 *Splinter Cell: Pandora Tomorrow* (PS2 US `SLUS-20958` v1.02)

[简体中文](README.md) | **English**

Final build: `v008` (English-slot single-player campaign + launcher UI + mission/title plates + 108 soft subtitles across 15 movies). Back to [Repository Overview](../README.en.md).

## Core Docs & Debugging Log Index

- [Lessons Learned](docs/LESSONS_LEARNED.en.md) ([简体中文](docs/汉化经验总结.md))
- Opening playtest notes — [v001开场测试.md (Chinese)](docs/v001开场测试.md)
- Single-player loading fix — [v002单人载入修正.md (Chinese)](docs/v002单人载入修正.md)
- Full single-player text & art — [v003单人全量汉化.md (Chinese)](docs/v003单人全量汉化.md)
- Start-game jump crash (unloaded ELF segment) — [v004开始游戏跳转异常.md (Chinese)](docs/v004开始游戏跳转异常.md)
- Flickering black-block glyphs (CLUT overwrite) — [v005字体闪黑块.md (Chinese)](docs/v005字体闪黑块.md)
- Single-player loading hang diagnosis — [v006单人载入卡死.md (Chinese)](docs/v006单人载入卡死.md)
- `256×256` paging & 16 KiB outer block fix — [v007字库压缩块修复.md (Chinese)](docs/v007字库压缩块修复.md)
- Movie soft subtitles — [v008影片中文字幕.md (Chinese)](docs/v008影片中文字幕.md)

## Final Toolchain (`tools/`, 30 files)

| Modules | Responsibility |
| --- | --- |
| `sc2_disc.py` / `sc2_inventory.py` / `sc2_prepare_full.py` / `sc2_merge.py` / `sc2_draft_pilot.py` / `sc2_translate_api.py` | Disc reader, text inventory, deduplication & merging |
| `build_sc2_full.py` / `sc2_full_int.py` / `sc2_full_launcher.py` / `sc2_launcher.py` / `sc2_system_text.py` | Full single-player text, launcher & system prompt builder |
| `sc2_gamefont.py` / `sc2_fixed_font.py` / `sc2_wide.py` / `check_sc2_wide.py` | Font compression, wide-char drawing & checks |
| `sc2_mission_art.py` / `sc2_prompt_art.py` / `sc2_title_art.py` | Mission TGX cards, controller/status bitmaps & title plates |
| `sc2_boot.py` / `build_sc2_boot_fix.py` | Boot-time ELF second-segment self-copy fix (`v004`) |
| `sc2_font_pages.py` / `build_sc2_font_fix.py` / `build_sc2_v007.py` / `check_sc2_font_pages.py` | `256×256` paging & `COMMON.LIN` < 16 KiB outer block fix |
| `sc2_movie_audio.py` / `sc2_movie_player.py` / `sc2_movie_intro.S` / `sc2_movie_loader.S` / `build_sc2_movies.py` / `check_sc2_movies.py` | Reuses SC1 PSS soft-subtitle pipeline for 15 movies (108 cues) |

> Excluded exploratory scripts: `build_sc2_pilot.py`, `build_sc2_loading_fix.py`.

## Incremental Build Order (requires user-supplied discs, tools & corpora)

1. `python -B tools/build_sc2_full.py` → `v003`
2. `python -B tools/build_sc2_boot_fix.py` → `v004`
3. `python -B tools/build_sc2_v007.py` → `v007`
4. `python -B tools/build_sc2_movies.py` → `v008`

Cross-game dependencies: imports from sibling `../sc1-splinter-cell/tools` and `../sc4-double-agent/tools`; also requires `chdman` (`CHDMAN_EXE`) and `7z` (`SEVEN_ZIP_EXE`). Note that `recover_v004_common` in `build_sc2_font_fix.py` requires `PCSX2_STATE_HELPER_DIR` pointing to a helper providing `oz_read_state.py`.
