# SC4《细胞分裂 4：双重间谍》（PS2 美版 `SLUS-21356`）

**简体中文** | [English](README.en.md)

终版：`v014`（English 入口全量文本 + 标题/加载简报图 + 双字面 `4bpp` 字体 + 25 段影片 280 条软字幕）。本目录同时作为 SC1/SC2/SC3 共用的容器解析、排版与宏块基础库。返回 [仓库总览](../README.md)。

## 核心文档与排坑索引

- [汉化经验总结](docs/汉化经验总结.md)（[English](docs/LESSONS_LEARNED.en.md)）
- **前期调查与容量实验**：[汉化范围与字库调查](docs/汉化范围与字库调查.md) · [英文文本盘点与试译 v001](docs/英文文本盘点与试译v001.md) · [OFF_LINS 回封小样 v001](docs/OFF_LINS回封小样v001.md) · [字库回封小样 v001](docs/字库回封小样v001.md) · [字库扩容上限小样 v001](docs/字库扩容上限小样v001.md) · [2500 字容量实测镜像 v001](docs/2500字容量实测镜像v001.md)
- **文本与字体排查**：[v001 黑屏现场排查](docs/v001黑屏现场排查.md) · [v002 小字库黑屏对照](docs/v002小字库黑屏对照.md) · [v003 中文空白字体绑定对照](docs/v003中文空白字体绑定对照.md) · [v004 冰岛首段中文试测](docs/v004冰岛首段中文试测.md) · [v005 全量文本试测](docs/v005全量文本试测.md) · [v006 原生 12px 四页试测](docs/v006原生12px四页试测.md) · [v007 原生 12px 裁边试测](docs/v007原生12px裁边试测.md) · [v008 图片与标题试测](docs/v008图片与标题试测.md) · [v009 原生 12px 思源黑体试测](docs/v009原生12px思源黑体试测.md) · [v010 按绘字比例切换字体](docs/v010按绘字比例切换字体.md)
- **影片软字幕排查**：[v011 冰岛影片软字幕试测](docs/v011冰岛影片软字幕试测.md) · [v012 冰岛影片播放对照](docs/v012冰岛影片播放对照.md) · [v013 影片启动内存池修复](docs/v013影片启动内存池修复.md) · [v014 全量影片软字幕](docs/v014全量影片软字幕.md)

## 终版工具链（`tools/`，共 28 个文件）

| 模块 | 职责 |
| --- | --- |
| `inspect_scda_resources.py` / `scan_scda_english.py` / `prepare_scda_translation.py` / `merge_scda_translation.py` / `repack_scda_off_lins.py` | UMD/LIN/LOC 解析、英文盘点、译文合并与离线回封 |
| `build_scda_playtest_iso.py` / `build_scda_font_capacity.py` / `build_scda_glyph_probe.py` / `build_scda_small_font_control.py` / `build_scda_title_binding_control.py` / `build_scda_trimmed_font_probe.py` / `build_scda_noto_font_iso.py` | 终版及 SC3 依赖的底座构建与字图编码模块 |
| `scda_full_loc.py` / `scda_startup_text.py` / `scda_mgm_font_pages.py` / `build_scda_full_text_iso.py` | `v005` 全量文本与按关卡用字打包 |
| `scda_logo_art.py` / `build_scda_image_iso.py` | `v008` 标题 LOGO、简报图与菜单内嵌贴图块级重压 |
| `scda_hybrid_font.py` / `scda_hybrid_renderer.py` / `build_scda_hybrid_font_iso.py` | `v010` 三页 `4bpp` 双调色板复用（1:1 Fusion Pixel / 缩放 Noto Sans SC） |
| `extract_scda_movie_voice.py` / `transcribe_scda_movies.py` / `scda_movie_subtitles.py` / `scda_movie_cue_data.py` / `scda_full_movie_renderer.py` / `verify_scda_movie_hooks.py` / `build_scda_full_movie_iso.py` | `v014` 音轨提取、`16×16` RGBA32 宏块软字幕、共享 855 字形掩码表、内存边界统一与指令检查 |

> 已排除早期探针脚本：`build_scda_iceland_probe.py`、`build_scda_movie_subtitle_probe.py`、`build_scda_native_font_iso.py`、`check_scda_pilot.py`、`scda_ocr_screens.ps1`。

## 核心入口示例

```powershell
# 提取某段影片的英语原轨为 16 kHz 单声道 WAV
python tools/extract_scda_movie_voice.py <ISO> <movie.int> <out.wav>

# 基于 v013 镜像与时间轴目录生成 v014 全量软字幕镜像
python tools/build_scda_full_movie_iso.py <v013_iso> <cues_dir> <noto_ttf> <out_iso> <report_json>
```
