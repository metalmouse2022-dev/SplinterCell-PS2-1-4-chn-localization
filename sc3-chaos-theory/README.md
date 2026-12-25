# SC3《细胞分裂 3：混沌理论》（PS2 美版 `SLUS-21137`）

**简体中文** | [English](README.en.md)

终版：`v006`（English 单人模式全量文本 + 160 张任务加载图与 3 处标题 + 22 段影片 310 条软字幕）。返回 [仓库总览](../README.md)。

## 核心文档与排坑索引

- [汉化经验总结](docs/汉化经验总结.md)（[English](docs/LESSONS_LEARNED.en.md)）
- [v001 菜单与灯塔小样](docs/v001菜单与灯塔小样.md)
- [v002 全量文本](docs/v002全量文本.md)
- [v003 启动乱码与单人 Loading](docs/v003启动乱码与单人Loading.md)
- [v004 启动字距与单人小字库](docs/v004启动字距与单人小字库.md)
- [v005 单人图片与标题](docs/v005单人图片与标题.md)
- [v006 单人视频字幕](docs/v006单人视频字幕.md)

## 终版工具链（`tools/`，共 26 个文件）

| 模块 | 职责 |
| --- | --- |
| `build_sc3_pilot.py` / `sc3_pilot_resources.py` / `sc3_lin_compression.py` / `sc3_inventory.py` / `sc3_prepare.py` / `sc3_review.py` / `sc3_text_id.py` / `sc3_api_drafts.py` | 读盘、资源盘点、文本 ID 与压缩封装 |
| `build_sc3_full.py` / `sc3_full_font.py` / `sc3_full_lin.py` / `sc3_magma_font.py` / `sc3_texture_catalog.py` | 全量文本与 Magma 字库回填 |
| `sc3_startup.py` / `sc3_startup_fixed.py` / `sc3_startup_spacing.py` | 启动器 14px 等距行扫描修复（29→213 字）与 +2px 字距补丁 |
| `build_sc3_v004.py` / `sc3_compact_solo.py` | 单人控件共用扩容 Prototype 并恢复 Bios 原规模、紧凑连续码位重映射 |
| `build_sc3_artwork.py` / `sc3_image_assets.py` | 160 张任务加载图与 3 处标题原位重绘 |
| `sc3_movie_audio.py` / `sc3_movie_drafts.py` / `sc3_movie_frame.py` / `sc3_movie_renderer.py` / `sc3_training_movie.py` / `build_sc3_movie_iso.py` | 移植四代软字幕管线（13 段剧情 + 9 段训练，共 310 条），并在匹配英语影片时隐藏训练占位文字 |

## 增量复建顺序（需自备底本、字体与译文库）

1. `py -3.12 -B tools/build_sc3_full.py` → 生成 `v002`（或 `v003` 基座）
2. `py -3.12 -B tools/build_sc3_v004.py` → 启动字距与单人小字库修复生成 `v004`
3. `py -3.12 -B tools/build_sc3_artwork.py` → 写入 160 张加载图与 3 处标题生成 `v005`
4. `py -3.12 -B tools/build_sc3_movie_iso.py --output build/SC3_US_zhCN_v006_rebuild.iso` → 写入 22 段影片 310 条软字幕生成 `v006`

跨代依赖：本目录直接复用 sibling 目录 `../sc4-double-agent/tools` 的 LIN/UMD 读取、图片辅助与软字幕排版模块。
