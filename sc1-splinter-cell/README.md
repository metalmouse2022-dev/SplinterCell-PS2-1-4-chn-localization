# SC1《细胞分裂》（PS2 美版 `SLUS-20652` v1.02）

**简体中文** | [English](README.en.md)

终版：`v005`（English 入口全量文本 + 简报/标题图片 + Noto Sans SC 12px 字库 + 19 段影片 320 条软字幕）。返回 [仓库总览](../README.md)。

## 核心文档

- [汉化工程经验](docs/汉化工程经验.md)（[English](docs/LESSONS_LEARNED.en.md)）
- [汉化进度与版本记录](docs/汉化进度.md)（[English](docs/PROGRESS.en.md)）
- [v003 载入与菜单修复记录](docs/v003载入与菜单修复.md)

## 终版工具链（`tools/`，共 28 个文件）

| 模块 | 职责 |
| --- | --- |
| `build_sc1.py` / `sc1_full.py` / `sc1_repack.py` / `sc1_disc.py` | 全量文本、图片与 LIN/IMG 容器打包入口 |
| `sc1_text.py` / `sc1_text_prepare.py` / `sc1_text_review.py` / `sc1_merge.py` / `sc1_drafts.py` | 英语 INT 提取、去重、术语与草稿合并 |
| `sc1_font.py` / `sc1_font_pack.py` / `sc1_font_wide.py` / `sc1_wide.py` / `sc1_font_pages256.py` | 7 套字库编码、双字节绘字与 7×256×256 分页 |
| `repair_sc1_loading.py` / `build_sc1_noto12.py` | `v002→v003` 载入崩溃修复、`v003→v004` Noto Sans SC 12px 替换 |
| `sc1_startup.py` / `sc1_art_title.py` / `sc1_brief_art.py` / `sc1_control_art.py` | 记忆卡/载入提示、标题金属字、简报与操作提示图重绘 |
| `sc1_movie_audio.py` / `sc1_movie_drafts.py` / `sc1_movie_tracks.py` / `sc1_movie_player.py` / `sc1_movie_player.S` / `build_sc1_movies.py` / `sc1_movie_preview.py` / `verify_sc1_movie_player.py` | PSS 音轨清单、软字幕编译、MIPS 解码帧绘字钩子与离线逐帧核验 |

> 已排除早期实验脚本：`sc1_font_eager.py`、`sc1_font_ordered.py`。

## 增量复建顺序（需自备底本、字体与译文库）

1. `python tools/build_sc1.py` → 生成 `v002`（需自备美版原盘与 `translation/`）
2. `python tools/repair_sc1_loading.py` → 从 `v002` 生成 `v003`（重排 7 张 256×256 公共字图）
3. `python tools/build_sc1_noto12.py` → 从 `v003` 生成 `v004`（替换 Noto Sans SC Medium 12px，可通过 `SC_FONT_NOTO` 指定字体）
4. `python tools/sc1_movie_audio.py --inventory-only` → 核对 69 个 PSS 原片清单
5. `python tools/build_sc1_movies.py` → 从 `v004` 生成 `v005`（写入 19 段影片 320 条软字幕，需自备 `translation/movie_v005/`）

跨代依赖：本目录脚本引用 sibling 目录 `../sc2-pandora-tomorrow/tools`（`sc2_disc`、`sc2_gamefont`）与 `../sc4-double-agent/tools`（`scda_hybrid_renderer`、`scda_movie_cue_data`）。
