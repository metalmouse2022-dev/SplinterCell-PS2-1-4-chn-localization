# OFF_LINS.UMD 回封小样 v001

**状态：独立 UMD 副本通过离线回读，未构建测试镜像。** 输入是美版 1.01 原 CHD 和[已验证的 2,500 字 LIN 小样](字库扩容上限小样v001.md)。只替换 `System\b04_ship.lin`，没有修改 `System\menu.lin` 或其他 LIN 的内容。原盘、图片和过场未写入，未启动模拟器。

## 包结构及校验结果

| 项目 | 结果 |
| --- | --- |
| 包尾目录 | 从原包与韩补参考确认：末尾 20 字节是目录尾标，目录有 681 项。副本的目录位置由 737,715,046 移到 737,815,302；长度、名称、标志和偏移都已从成品回读。 |
| 目标包 | 剔除上轮独立 LIN 文件所带的 10 字节原槽填充，目录记录真实成员长度 14,049,455 字节，再按原格式补 1 字节到 16 字节边界。 |
| 后续资源 | 680 项统一后移 100,256 字节，长度不变。独立扫描找到 39 个 LIN 头，均与目录一致；后 38 个 LIN 逐个比对字节和 SHA-256，完全相同。 |
| 非目标内容 | 从第二个 LIN 到目录之前共 723,765,846 字节整段比较相同，覆盖后续关卡、非 LIN 成员和间隙。后续 LIN 的附段按其自身长度和块边界校验；保留原主头中的附段提示值。 |
| 目标内容 | 按副本目录读取首个 LIN，将其重新解压：原 224 个字形保留、新增 2,500 个字形逐个查码并核对像素。该 LIN 的 `pregamemenus_int.loc` → `LOADSAVE/NewGame` 回读为 `新游戏`。 |

## 产物及边界

- `work/off_lins_capacity_v001/OFF_LINS.CAPACITY2500.TEST_ONLY.UMD`：737,854,576 字节，只是资源文件，并非 ISO 或可启动版本。**不要覆盖原盘中的同名文件槽**；副本比原 UMD 大 100,256 字节。
- `work/off_lins_capacity_v001/readback.json`：离线状态、源/目标长度、搬移区哈希及 39 个 LIN 各自的前后偏移、长度与 SHA-256。
- 当前只有首份 LIN 包含新字库和探针。「新游戏」读回不等于标题画面会使用首份 LIN 的文本，也未证明游戏可加载 512×512 字图。后续若构建测试镜像，需先核查实际菜单入口和光盘文件布局。

## 复现

```powershell
$chdman = '<path-to-chdman.exe>'
$font = '<path-to-Fusion-Pixel-12px.ttf>'
python -B .\tools\repack_scda_off_lins.py .\929267472.chd .\backup\SCDA_PS2_KOR_v1.0.reference.zip $chdman $font .\translation\scan_v001 .\work\font_capacity_v001 .\work\off_lins_capacity_recheck
```
