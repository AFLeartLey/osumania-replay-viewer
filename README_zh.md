[English](README.md) · **简体中文**

# osu!mania Replay Video Renderer

界面语言支持 **简体中文 / English / 日本語 / 한국어**。

读取 osu!stable 的 `.osr` 回放、`.osu` 谱面和皮肤，在本地重现 osu!mania 游玩画面。无需启动游戏，就能对照录制成绩检查判定、在时间轴上定位断连、调整按键可视化，再用 FFmpeg 把整首曲目或选定片段导出为视频。

![Neon Pulse 4K 示范回放，左侧为实时预览和时间轴，右侧为游戏画面与插件设置](docs/images/hero.webp)

[界面展示](#界面展示) · [功能介绍](#功能介绍) · [安装与运行](#安装--运行) · [使用教程](#使用教程) · [插件开发](#插件开发) · [常见问题](#常见问题)

## 界面展示

截图来自内置的 **Demo Artist - Neon Pulse** 和 **DemoPlayer**。点击图片可查看原图。

| 回放列表 · 搜索与谱面匹配 | 成绩 · 录制记录与模拟判定 |
| --- | --- |
| [![回放列表和预览播放器](docs/images/replays.webp)](docs/images/replays.webp) | [![成绩对照、六类判定和时间轴标记](docs/images/score.webp)](docs/images/score.webp) |
| **谱面分析 · 键型、细分类型与技能** | **画面 · 管理插件和导入 tosu 插件** |
| [![展开谱面分析，查看协调、叠键串、密度和纵连型 WC](docs/images/analysis.webp)](docs/images/analysis.webp) | [![七个内置插件的开关与导入按钮](docs/images/plugins.webp)](docs/images/plugins.webp) |
| **按键情况绘制 · 轨道模式与标线** | **导出 · 片段范围与实时进度** |
| [![分别调整按下、松开、判定标线的粗细和透明度](docs/images/lines.webp)](docs/images/lines.webp) | [![CPU 导出进度、帧数、速度、剩余时间及取消按钮](docs/images/export.webp)](docs/images/export.webp) |
| **设置 · 语言、主题与快捷键** | **英文界面 · 浅色主题与结算页** |
| [![设置中的语言选择器和快捷键表](docs/images/settings.webp)](docs/images/settings.webp) | [![英文控制台中关闭插件后的结算画面](docs/images/english.webp)](docs/images/english.webp) |

## 功能介绍

### 回放与预览

- **本地索引**　读取 `osu!.db`，扫描 `Songs/`、`Replays/`、`Data/r/` 和 `Skins/`，缓存索引并按 MD5 匹配谱面。找不到对应版本时还会检查 `Exports/` 中的 `.osz`。可按曲名、玩家、难度或 Mod 搜索，筛选缺谱面的回放，也可单独打开文件。
- **时间轴**　拖动定位，前后跳 5 秒，或在已选判定之间循环跳转。默认标记断连、Miss、50 和 100。可在「成绩」切换类别、调整颜色，点击标记列表中的一项从该判定前 1 秒查看。
- **播放控制**　预览速度可选 0.25× 至 2×，会叠加回放的 Mod 倍速。预览使用谱面音乐，预览音量和倍速不改变导出设置。
- **画面与外观**　读取 `skin.ini` 和 `@2x` 素材，按皮肤布局绘制轨道、长条、判定和连击。可同步本机 stable 流速，切换随 BPM 缩放，调整背景亮度、模糊、血条、判定误差条和结算页淡入淡出。控制台支持四种语言、深浅主题和自定义主题色。

### 成绩、判定与谱面分析

「成绩」显示回放记录的评级、分数、准度、最大连击，以及模拟得到的 PP、UR 和连击段。六类判定为 MAX（300g）、300、200、100、50、Miss。记录与模拟有出入时，页面会提示差异。**时间轴上的判定来自模拟**，包括示范回放在内，都可能与录制汇总不同。

| 项目 | 如何解读 |
| --- | --- |
| ScoreV1 / ScoreV2 | V1 合并长条头尾判定，没有固定的连击总分。V2 分开判定头尾。谱面匹配且记录完整时，可从总分扣除准度分估算连击分，有取整误差。无法反推时显示模拟值。 |
| 血量与输入空档 | 对匹配谱面的 ScoreV2 回放，程序结合血量曲线和按键帧推测是否漏录一次短按。自动推测不使用录制成绩，候选计分过程一致时默认选用一个。多列可能得到同一结果，无法据此确定实际按键。 |
| 复核输入 | 判定有差异时，符合条件的回放可用「检查输入空档」查找与记录吻合的候选。可改选候选或「不补按，使用原始输入」。选择同时影响预览和导出，不改写 `.osr`。 |
| 难度与密度 | 展开「谱面分析」查看官方 SR、Sunny 星数、段位估计、OD、BPM、变速点、单点与长条数量、长条比例、平均与峰值每秒物件数。 |
| 键型与技能 | 离线运行 LeoBlackMT 的 [ManiaMapAnalyser](https://github.com/LeoBlackMT/osumania_map_analyser)（MIT）。合并同类键型后最多列出五项，显示可用的细分类型及占比。技能条涵盖叠键、纵连、长条、耐力、单点串和技术。 |

额外的 LN Chordjack 统计按相邻长按和弦对计数。两组长按起点按播放速度换算后相隔不超过 250 毫秒，且至少有一列重复，计为一组。

### 插件与按键可视化

在「画面 → 插件」逐项开关，也可以一键开启全部内置插件或全部关闭。窗口可在预览中拖动、缩放，单独设置不透明度和结算页可见性。导出时，七个内置插件由 Python 直接绘制。

| 内置插件 | 显示内容 |
| --- | --- |
| [PP 显示](plugins/pp-counter) | 当前 PP、FC 预测、SS 满分 PP 和星数。 |
| [判定统计](plugins/judgement-stats) | 六类判定的实时计数与 MA 比值（MAX / 300）。 |
| [Mod 显示](plugins/mod-display) | 当前 Mod，可用文字、默认图标或皮肤图标。 |
| [UR 显示](plugins/ur-display) | 不稳定率和平均打击偏移，区分偏早与偏晚。 |
| [打击分布](plugins/hit-error-scatter) | 按判定着色的时间与打击偏移散点图。 |
| [歌曲难度分析](plugins/map-analyser) | Sunny 星数、段位估计、主要键型和随时间变化的难度曲线。 |
| [按键情况绘制](plugins/key-visualizer) | 各列按键时长、判定标线与窗口中的每秒按键数（KPS）。 |

**窗口模式**在独立区域滚动显示按键历史，可调时间跨度。**轨道模式**让按键条对齐谱面轨道与变速，可选画在音符上方或下方。两种模式都能调整条宽、实心或空心样式。在「标线」中分别设置按下、松开和判定线的粗细及透明度，粗细设为 0 即可隐藏该线。

第三方 tosu 插件可用「导入 ZIP」或「导入文件夹」添加，导入后可配置、停用或删除。外置 HTML 插件在 iframe 中运行，导出时通过无头 Chrome 或 Edge 合成。

### 声音与视频导出

- **Mod 与混音**　导出时 DT 为 1.5×、HT 为 0.75×，NC 为 1.5× 并升调。音乐和打击音效分别调节。音效优先使用谱面自带文件，再查找皮肤音效，缺失时合成默认音效。画面还处理 HD、FI、FL、镜像和有随机种子的 Random 等效果。
- **整首与片段**　片段包含起点，不含终点。分数、连击和统计从头计算，混音后再裁切，保留跨越切入点的音效。外置插件还需接收切入前的帧，靠后的片段可能需要更长准备时间。
- **编码**　提供 720p 到 4K 预设、自定义尺寸和 15–240 fps。容器有 MP4、MKV、WebM、MOV、AVI。高级选项可选处理器或显卡、编码器、编码速度、CRF 或固定码率。可用组合取决于 FFmpeg 和硬件，WebM 默认使用 VP9。
- **进度与取消**　导出期间锁定设置，显示百分比、帧数、渲染速度和预计剩余时间。点击「取消导出」后等待清理完成。程序先写临时文件，成功后才替换目标文件，取消时保留原有同名文件。

## 安装 / 运行

项目以 **Windows** 为主。可以直接从源码运行，也可以自行打包成桌面版。

### Windows 桌面版

从 [GitHub Releases](https://github.com/AFLeartLey/osumania-replay-viewer/releases) 下载 `OMReplayRenderer-*.exe`，双击运行。也可以按 [BUILD.md](BUILD.md) 自行构建。单文件包含 Python、FFmpeg、转谱工具和七个内置插件。需要 Microsoft Edge WebView2 运行时与 .NET Framework 4.6.2 或更高版本。关闭窗口会退出本地服务，请等导出完成。自检和日志位置也见 BUILD.md。

### 源码运行

| 依赖 | 要求 |
| --- | --- |
| Python | 3.10 或更高版本，推荐使用已验证的 3.14 x64。依赖见 [requirements.txt](requirements.txt)。 |
| FFmpeg | 用于混音和编码。将 `ffmpeg.exe` 所在目录加入 `PATH`，也可放在项目根目录，或在「设置 → 程序位置」指定可执行文件。 |
| Chrome / Edge | 可选。源码版优先用它打开独立窗口，也可通过默认浏览器访问控制台。导出外置 HTML 插件时需要其中之一。 |
| GPU | 可选。需显卡驱动和支持相应硬件编码器的 FFmpeg。程序试编码检测 NVENC、AMF、QSV 等，未找到可用硬件编码器时使用 CPU。 |

在项目根目录创建虚拟环境并安装依赖，无需激活环境。

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

双击 `start.bat` 或运行以下命令。脚本优先使用 `.venv`，找不到时调用系统的 `python`。

```powershell
.\start.bat
```

也可以直接运行 Python。以下两条命令任选一条。

```powershell
# 启动本地服务并打开控制台
.\.venv\Scripts\python.exe app.py

# 只启动服务，手动在浏览器中打开终端显示的地址
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 24050 --no-browser
```

默认地址为 <http://127.0.0.1:24050>。端口被占用时会依次尝试后两个端口，再由系统分配空闲端口。以终端打印的地址为准。源码版可在终端按 `Ctrl+C` 停止。

**可选转谱工具**　原生 mania 谱面无需额外编译。若 ScoreV2 回放使用 osu!standard 转谱，源码版需按 [构建说明](BUILD.md) 准备支持 2024 edition 的 Rust 和 Cargo，然后运行以下命令。

```powershell
cargo build --locked --release --manifest-path native/mania-convert/Cargo.toml --target-dir build/native
```

## 使用教程

只想试用时，点击首页的「先用示范回放试试」或「设置 → 载入示范回放」。程序会生成一套 4K 谱面、回放、音乐、背景和皮肤，直接从第 4 步开始。

1. **选目录**　点击「选择 osu! 文件夹」，选包含 `Songs` 的 osu!stable 根目录。也可以打开右上角「设置」，浏览或粘贴目录。
2. **扫描**　首页选好目录后会自动扫描。从设置修改目录时，点击「重新扫描」。等到提示「目录扫描完成」。
3. **选回放**　在「回放」中搜索并点击一条记录。若显示「缺谱面，点此指定」，搜索对应难度或点「浏览 .osu」。也可点「打开文件」选择单独的 `.osr`，再指定谱面。
4. **复盘**　打开「成绩」，核对记录与模拟值。点击判定类别，在时间轴上查看标记。向下展开「谱面分析」查看细分键型。若出现补按提示，确认预览和导出要用哪一组输入。
5. **调画面**　在「画面 → 轨道与皮肤」选择皮肤和流速。按需调整背景和结算页，开启需要的插件。例如在「按键情况绘制」选「轨道模式」，再调整「标线」。
6. **截片段**　在「导出」选择「整首」或「片段」。拖动时间轴两端的手柄，或将播放头移到目标位置按 `I`、`O`。也能点「用当前时间」或输入谱面时间，如 `1:28.384`。核对下方换算后的输出时长。
7. **开始导出**　选择分辨率、帧率和格式，调节音乐及打击音效。确认「保存到」和文件名，留空文件名可自动命名。需要切换 CPU / GPU 时展开「高级编码选项」。点击「导出视频」或「导出片段」。
8. **找到视频**　完成后在「导出」底部查看完整路径。源码版默认保存到项目下的 `outputs/`，桌面版默认保存到 `%LOCALAPPDATA%\OMReplayRenderer\outputs`。

### 键盘快捷键

加载回放后使用。快捷键列表见 [views.js](web/js/views.js)，按键处理见 [app.js](web/js/app.js)。

| 按键 | 操作 |
| --- | --- |
| `空格` | 播放 / 暂停 |
| `←` / `→` | 从当前谱面时间后退 / 前进 5 秒，长按可连续跳转 |
| `[` / `]` | 循环定位上一处 / 下一处已选标记 |
| `↑` / `↓` | 调整当前聚焦的滑杆数值 |
| `←` / `→`（片段手柄聚焦时） | 将该端点向前 / 向后微调 0.1 秒 |
| `I` / `O` | 将当前时间设为片段起点 / 终点 |
| `Home` | 回到时间轴开头 |
| `Esc` | 从画面元素详情返回元素列表 |

## 插件开发

以 [按键情况绘制](plugins/key-visualizer) 为例查看文件格式。自定义插件使用独立目录 `plugins/<plugin-id>/`，目录名即插件 ID。导入同名插件可能覆盖已有目录，请先检查名称。

| 文件 | 用途 |
| --- | --- |
| `index.html` | 必需。iframe 入口。导入文件夹时放在根目录，导入 ZIP 时程序选择层级最浅的入口。 |
| `manifest.json` | 可选。`name` 和 `description` 提供默认文本，`names`、`descriptions` 是语言映射。可指定 `default_width`、`default_height`、`default_x`、`default_y`、`default_opacity`、`default_show_on_results` 等。外置插件不要声明 `builtin: true`。 |
| `settings.json` | 可选。表单数组，每项用 `uniqueID`、`type`、`title` 和 `value` 定义。支持 `checkbox`、`options`、`number`、`color`、`text`。字段标题和选项文字可分别用 `labels` 翻译。 |
| `metadata.txt` | 可选。兼容 tosu 的名称、作者、说明和分辨率等元数据。 |

语言键为 `zh`、`en`、`ja`、`ko`。例如 `"names": {"en": "Key visualizer", "ja": "キー入力表示"}`，缺少当前语言时使用 `name`。设置项的 `labels` 同理，回退到 `title`，选项则回退到 `label`。

预览和导出时，宿主按回放时间向托管 iframe 推送数据。可使用下列兼容接口，也可监听 `om:frame`、`om:settings` 事件，从 `event.detail` 读取帧数据包或设置值。

| WebSocket | HTTP 快照 | 主要内容 |
| --- | --- | --- |
| `/websocket/v2` | `/json/v2` | 谱面、游玩状态、Mod、分数、准度、连击、判定、PP 和结算数据 |
| `/websocket/v2/precise` | `/json/v2/precise` | `currentTime`、各列 `keys` 的按下状态与计数、`hitErrors`、`kps` |
| `/ws` | `/json` | 旧版 gosumemory 格式 |

`/api/settings/<pid>` 返回当前插件设置，`/api/calculate/pp` 返回当前会话的星数与 PP 数据。具体字段见 [plugin_manager.py](om_renderer/plugin_manager.py)、[server.py](om_renderer/server.py) 和 [tosu_protocol.py](om_renderer/tosu_protocol.py)。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 未找到 FFmpeg 可执行文件 | 在「设置 → 程序位置」填写 `ffmpeg.exe` 的完整路径。桌面版可留空使用内置版本。 |
| 仅 CPU，显卡不可用 | 检查驱动和 FFmpeg 是否包含对应编码器，例如 `h264_nvenc`、`h264_amf` 或 `h264_qsv`。程序会实际试编码，检测失败仍可选「处理器」。 |
| 已启用外部第三方 tosu 插件，但未检测到 Chrome / Edge 浏览器 | 在设置中填写浏览器可执行文件路径，或停用外置插件。桌面窗口使用的 WebView2 无法代替导出合成器。 |
| 缺谱面或模拟结果与回放记录不同 | 确认谱面版本和难度。可在设置中勾选「忽略 osu!.db，直接扫描 Songs（较慢）」后重新扫描，或手动指定原版 `.osu`。即使匹配，输入空档也可能导致差异。 |
| 切片时间无效 | 起点必须早于终点，两者都要在时间轴范围内。可重新拖动手柄，或按 `分:秒.毫秒` 输入。 |
| FFmpeg 编码失败 | 在「导出」查看具体错误。可先用 MP4、H.264、处理器和短片段验证，再切换硬件编码或其他格式。 |

## 项目结构

```text
app.py / start.bat        启动入口与 Windows 快捷脚本
build.ps1 / BUILD.md      Windows 桌面版打包与运行说明
assets/                   应用图标与生成脚本
om_renderer/              Flask API、扫描、模拟、原生绘制、音频与视频导出
native/mania-convert/     ScoreV2 所需的 osu!standard 转谱工具
web/
  js/                     控制台逻辑
  locales/                四种语言文本
  vendor/mania-patterns/  随附的离线键型分析模块
plugins/                  内置和导入的插件
tests/                    单元测试、切片验证与计分核验工具
docs/images/              README 界面截图，英文版见 en/
```

<details>
<summary>开发验证与计分核验</summary>

在项目根目录运行单元测试和 FFmpeg 切片验证。后者要求 `ffmpeg` 在 `PATH` 中。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m tests.check_clip
```

扫描后，将下方路径替换为实际的索引文件名。此例抽查最多 50 条无 Mod 回放，可直接用于示范索引。

```powershell
.\.venv\Scripts\python.exe -m tests.audit_scores .cache/实际索引文件名.json --limit 50 --mods NM
```

只指定索引中已有的 Mod 组合，否则程序会提示 `No matching replays`。可将 `--mods NM` 换为 `--all-v2` 来选择 ScoreV2。`--blind-life` 在推测前清除录制成绩统计，`--compare-ppy` 固定判定和连击序列对比计分公式，不运行 lazer 输入处理。`reference_delta` 为重算分减去回放记录分。用 `--report` 指定尚不存在的 JSONL 报告路径。

</details>

## 致谢

- [LeoBlackMT / osumania_map_analyser](https://github.com/LeoBlackMT/osumania_map_analyser) 提供 ManiaMapAnalyser。随附的解析器与键型模块来自[此版本](web/vendor/mania-patterns/README.md)。
- 按键可视化参考 [Mania-Visualization-Project / ManiaRTRender](https://github.com/Mania-Visualization-Project/ManiaRTRender)。
- 计分核验参考 [ppy/osu 的 ManiaScoreProcessor](https://github.com/ppy/osu/blob/5da0a8a3b12da3073768612993667fd3555748d8/osu.Game.Rulesets.Mania/Scoring/ManiaScoreProcessor.cs)。感谢 rosu-pp-py、FFmpeg 和 tosu 及其贡献者。

## 许可证

本项目采用 [GPL-3.0](LICENSE) 许可证。随附的第三方组件（包括 FFmpeg 和 ManiaMapAnalyser）沿用各自的许可证，详见[第三方组件声明](THIRD_PARTY_NOTICES.md)。
