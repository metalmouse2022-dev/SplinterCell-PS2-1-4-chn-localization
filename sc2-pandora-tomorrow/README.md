# SC2《细胞分裂 2：明日潘多拉》（PS2 美版 `SLUS-20958` v1.02）

**简体中文** | [English](README.en.md)

终版：`v008`（English 单人战役 + 公共启动界面 + 任务图/标题 + 15 段影片 108 条软字幕）。返回 [仓库总览](../README.md)。

## 核心文档与排坑索引

- [汉化经验总结](docs/汉化经验总结.md)（[English](docs/LESSONS_LEARNED.en.md)）
- [v001 开场测试](docs/v001开场测试.md)
- [v002 单人载入修正](docs/v002单人载入修正.md)
- [v003 单人全量汉化](docs/v003单人全量汉化.md)
- [v004 开始游戏跳转异常](docs/v004开始游戏跳转异常.md)
- [v005 字体闪黑块](docs/v005字体闪黑块.md)
- [v006 单人载入卡死](docs/v006单人载入卡死.md)
- [v007 字库压缩块修复](docs/v007字库压缩块修复.md)
- [v008 影片中文字幕](docs/v008影片中文字幕.md)

## 终版工具链（`tools/`，共 30 个文件）

| 模块 | 职责 |
| --- | --- |
| `sc2_disc.py` / `sc2_inventory.py` / `sc2_prepare_full.py` / `sc2_merge.py` / `sc2_draft_pilot.py` / `sc2_translate_api.py` | 光盘读取、文本盘点、去重与译文合并 |
| `build_sc2_full.py` / `sc2_full_int.py` / `sc2_full_launcher.py` / `sc2_launcher.py` / `sc2_system_text.py` | 单人全量文本、启动器与系统提示构建 |
| `sc2_gamefont.py` / `sc2_fixed_font.py` / `sc2_wide.py` / `check_sc2_wide.py` | 字库压缩、宽字符绘字与检查 |
| `sc2_mission_art.py` / `sc2_prompt_art.py` / `sc2_title_art.py` | 任务简报 TGX、手柄/状态提示图与标题重绘 |
| `sc2_boot.py` / `build_sc2_boot_fix.py` | `v004` ELF 第二加载段启动期自拷贝修复 |
| `sc2_font_pages.py` / `build_sc2_font_fix.py` / `build_sc2_v007.py` / `check_sc2_font_pages.py` | 256×256 分页与 `COMMON.LIN` 外层 16 KiB 压缩块上限修复 |
| `sc2_movie_audio.py` / `sc2_movie_player.py` / `sc2_movie_intro.S` / `sc2_movie_loader.S` / `build_sc2_movies.py` / `check_sc2_movies.py` | 复用一代 PSS 软字幕方案，写入 15 段影片 108 条字幕并做离线校验 |

> 已排除早期探针脚本：`build_sc2_pilot.py`、`build_sc2_loading_fix.py`。

## 增量复建顺序（需自备底本、工具与译文库）

1. `python -B tools/build_sc2_full.py` → 生成 `v003`
2. `python -B tools/build_sc2_boot_fix.py` → 修复启动段跳转生成 `v004`
3. `python -B tools/build_sc2_v007.py` → 256×256 分页 + 外层压缩块控制生成 `v007`
4. `python -B tools/build_sc2_movies.py` → 从 `v007` 生成 `v008`（15 段影片 108 条软字幕）

跨代依赖：本目录引用 `../sc1-splinter-cell/tools`（字体/标题/字幕汇编）与 `../sc4-double-agent/tools`（光盘与编码基础）；另需 `chdman`（`CHDMAN_EXE`）和 `7z`（`SEVEN_ZIP_EXE`）。
