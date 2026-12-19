# osu!mania Replay Video Renderer

不依赖 osu! 客户端本身，直接解析 `.osu` 谱面、`.osr` 回放与皮肤（`skin.ini` 与素材），离线高速渲染 **osu!stable 原生风格** 的 osu!mania 回放视频，并内置 **Material Design 3 控制台** 与 **兼容 tosu 的插件系统**。

---

## Windows 桌面版

双击 `dist/OMReplayRenderer.exe` 即可启动。程序内置 FFmpeg，窗口依赖系统 WebView2。构建方法、运行时要求与日志路径见 [BUILD.md](BUILD.md)。

## 查看回放与导出片段

1. 在「目录与回放」加载回放。切到「查看」，按空格播放或暂停，左右方向键前后移动 5 秒。「停止」回到预览起点。音乐随倍速变调，播放速度会叠加 DT 或 HT。查看时使用谱面音乐，导出时另行混入打击音效。
2. 在预览下方展开「判定标记与颜色」。默认只标记模拟断连。点彩条或按 `[`、`]` 定位到选中类别的前后判定。查看页列表可定位到判定前 1 秒。筛选、颜色和信息卡显示项保存在当前浏览器或 WebView 的本地存储。
3. 在「导出」拖动预览时间轴，分别点起点和终点旁的「用当前时间」，或直接输入谱面时间，单位为毫秒。终点不包含在片段中。导出使用整首模拟和混音，保留切入点之前的连击、分数与插件统计。外部插件需要先推送切入点之前的帧，长曲可能耗时。
4. 在信息卡底部选择要显示的字段。键型分析使用随附的 [ManiaMapAnalyser 模块](web/vendor/mania-patterns/README.md)。额外的 LN Chordjack 计数为间隔不超过 250 毫秒且至少有一轨重复的相邻长按和弦对。连击段由模拟得到。完整匹配谱面的 ScoreV2 记录可从总分扣除准度分来估算连击分，存在取整误差。缺少完整记录时显示模拟值。ScoreV1 没有固定连击总分。
5. 「插件」中的按键可视化支持调整宽度、按下与松开标线粗细。轨道内模式还可选择在音符上方或下方绘制。

## 源码环境要求与安装

1. **Python 3.10+**（推荐使用虚拟环境 `.venv`）
2. **FFmpeg**：用于音频混音与视频编码（支持在系统 `PATH` 中自动查找或在控制台配置可执行文件路径；GPU 编码需对应显卡驱动与带 `h264_nvenc` / `h264_amf` / `h264_qsv` 等编码器的 FFmpeg）。
3. **Chrome / Edge（可选）**：仅在使用独立应用窗口启动控制台或启用**第三方外置 tosu 插件**的离线帧合成时需要；仅使用内置插件时无需浏览器合成器。

安装 Python 依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

主要依赖见 [requirements.txt](requirements.txt)：`flask`、`flask-sock`、`numpy`、`pillow`、`opencv-python`、`rosu-pp-py`、`scipy` 等。

---

## 快速启动与使用流程

### 启动方式

```powershell
# 方式 1：双击或运行启动脚本（优先使用 .venv）
.\start.bat

# 方式 2：使用虚拟环境命令行启动（默认监听 127.0.0.1:24050 并弹出独立应用窗口）
.\.venv\Scripts\python.exe app.py

# 自定义主机 / 端口 / 仅后台启动服务
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 24050 --no-browser
```

启动后控制台默认访问地址为 `http://127.0.0.1:24050`。

### 操作步骤

1. **扫描 osu! 目录（或使用示范环境）**：
   - 在控制台中选择本地 `osu!` 根目录并扫描，后台异步解析 `osu!.db`（缺失时回退扫描 `Songs/`）、`Replays/`、`Data/r/` 与 `Skins/`，页面实时展示扫描进度条。
   - 若本机暂无 osu! 目录，可点击右上角 **「创建示范测试环境」**，自动生成 4K 测试谱面、音频、皮肤与回放以直接体验全流程。
2. **选择回放与谱面**：
   - 支持按关键字搜索回放与 osu!mania 谱面；选定 `.osr` 后自动按 MD5 匹配对应 `.osu` 谱面，也可手动指定匹配谱面。
   - 加载后展示谱面背景、Sunny 星数、估测段位、官方 SR、OD、BPM、RC/LN 数量，以及玩家得分、准度、Combo、PP、UR 与各判定计数。
3. **调整原生视觉与音频设置**：
   - 选择皮肤（支持 `__default__` 内置默认皮肤或自定义皮肤）、流速（Scroll Speed，支持开关随 BPM 缩放）、背景暗化与模糊程度。
   - 独立调节背景音乐音量与打击音效音量（支持 Beatmap 自定义音色与皮肤音效叠加、DT/NC 变调变速与 HT 降速）。
   - 控制原生 HUD（血条、Hit Error Bar、回放水印、结算页面与淡入淡出时长、正/反落方向覆盖）。
4. **配置插件与实时预览**：
   - 开启/关闭各类内置插件或导入第三方 tosu 插件（`.zip`），调整位置、尺寸、透明度及是否在结果页继续显示。
   - 拖动预览时间轴实时查看任意时刻的游戏帧/结算页与插件叠加效果，并可在预览画面上直接拖拽/缩放插件窗口。
5. **导出视频**：
   - 在视频设置中选择渲染设备（**GPU 硬件加速**或 **CPU 软件编码**）、分辨率、帧率、输出容器（如 MP4 / MKV / WebM）、编码器与画质参数及输出目录。
   - 点击开始渲染后，配置会安全锁定并实时显示进度百分比、当前渲染帧率（FPS）与预计剩余时间；所有配置会自动持久化并在下次打开时恢复。

---

## 核心功能详解

### 1. osu!stable 原生画面复刻
- **全键数与常见 Mod**：支持 4K–10K 与 `DT / NC / HT / EZ / HR / HD / FI / FL / MR / RD / NF / SD / PF / ScoreV2`。
- **精确皮肤解析与比例缩放**：完整解析 `skin.ini`（`ColumnStart`、`ColumnWidth`、`HitPosition`、`LightPosition`、`ScorePosition`、`ComboPosition`、`UpsideDown`、`KeysUnderNotes`、`NoteFlipWhenUpsideDown`、SV 流速及 `@2x` 纹理）。严格区分 `640×480` 布局坐标与 `768p` 基准纹理缩放（`768/480`），避免接收器、边框、判定图与分数字符被拉伸。
- **忠实 LN（长条）绘制**：缺失 `NoteImage#T` / `mania-noteT` 或全透明尾部贴图时不额外绘制多余 `LNHead`，按稳定相位平铺裁切 LN 主体并支持正/反落。
- **原生 HUD 与结算页**：包含分数/准度精灵字、圆形进度饼图、连击弹跳、判定动画、垂直血条、Hit Error Bar 与完整 Ranking Screen。关闭所有插件后即输出纯净的 osu!stable 原生风格回放。

### 2. 回放解析与 ScoreV1 / ScoreV2 模拟

- ScoreV1 模拟奖励槽和长按连击。ScoreV2 分别判定长按头尾，按连击权重和准度曲线累计分数。
- ScoreV2 遇到输入空档时，程序用回放血量采样、帧间隔和同列按键间隔检查是否可能漏记一次短按。只有可行方案的逐事件计分一致时，才自动采用推测输入。预览和导出会提示补按，可在回放卡切换候选或恢复原始输入。重新加载将重新计算，不会改写回放。血量模型有近似，推测的列号和按键时长不能当作真实操作。
- 若自动推算没有结果且判定仍有差异，可手动检查输入空档。手动检查会使用录制判定数，并按总分和连击筛选可供查看的候选。
- 模拟仍可能在密集长按、漏键、同轨连续音符和变速 Mod 下产生差异。精确复盘时请对照原始回放。信息卡会提示六类判定计数、最大连击或分数不一致的情况。
- 可用 `python -m unittest discover -s tests` 运行单元测试，用 `python -m tests.check_clip` 验证 FFmpeg 切片。使用 `python tests/audit_scores.py .cache/实际索引文件名.json --limit 50 --mods V2 NM HRV2 DTV2` 只读对账，需提前扫描谱面库。
- 加上 `--all-v2 --compare-ppy --jobs 8 --report build/v2-comparison.jsonl` 可对同一批模拟事件比较计分公式。全库模式请去掉 `--limit` 和 `--mods`，并指定尚不存在的报告文件名。
- 使用 `python -m tests.audit_scores .cache/实际索引文件名.json --all-v2 --year 2026 --local-songs --blind-life --compare-ppy --jobs 8 --report build/life.jsonl` 复测本地可播放回放。模拟前清空六类判定、分数、最大连击和全连标记，计算后再核对。报告的 `life_recovery` 和 `raw` 分别保留推算依据与原始输入结果。去掉 `--blind-life` 可单独核对原始输入。
  - `reference_delta` 的三个数均为重算分减去回放头总分。`ppy` 使用 [ppy/osu mania 计分公式](https://github.com/ppy/osu/blob/5da0a8a3b12da3073768612993667fd3555748d8/osu.Game.Rulesets.Mania/Scoring/ManiaScoreProcessor.cs)，`ppy_v2_weights` 换成 stable 的连击与准度权重，`ppy_v2_weights_and_mods` 再应用 stable 的倍率和舍入顺序。
  - 对照固定了判定和连击序列，只比较计分，未运行 lazer 的输入处理。回放头仅含汇总数据，候选事件用于定位差异。
- 通过时间索引二分结构实现 $O(\log N)$ 的任意时间戳状态、按键区间与判定分布查询。

### 3. 高速离线渲染与目录扫描
- **原生内置插件直绘**：全部 7 个内置插件由 `BuiltinPluginsRenderer`（Pillow + OpenCV + 局部卡片/散点增量缓存）直接在帧缓冲合成，免去无头浏览器逐帧截图开销；仅在启用第三方外置 tosu 插件时启动精简版 `/compositor?only_external=1`。
- **多线程流水线导出**：`NativeManiaRenderer` 采用定点 `uint16` 向量化混合与预缩放贴图缓存，`VideoExporter` 结合 `ThreadPoolExecutor` 多核并行生成帧并通过有界异步队列管道送入 FFmpeg（自动探测 NVIDIA NVENC / AMD AMF / Intel QSV）。
- **快速索引缓存**：`.osr` 仅解析头部元数据跳过 LZMA 解压，`osu!.db` 解析与多线程 `os.scandir` 结合增量时间戳/文件大小缓存。

### 4. Material Design 3 控制台与兼容 tosu 的插件体系
- **主题系统**：基于种子色（Seed Color）动态生成完整 Material Design 3 Tonal 色板，支持浅色 / 深色模式并实时同步到控制台与内置插件。
- **兼容接口**：
  - WebSocket：`/websocket/v2`、`/websocket/v2/precise`、`/ws`
  - HTTP JSON：`/json/v2`、`/json/v2/precise`、`/json`、`/api/calculate/pp`、`/api/settings/<pid>`

---

## 内置插件（共 7 个）

| 插件 | 目录 | 功能说明 |
|---|---|---|
| **PP 显示** | `plugins/pp-counter` | 实时当前 PP、FC 预测 PP、SS 满分 PP 与星数 |
| **判定统计** | `plugins/judgement-stats` | 实时统计 `300g / 300 / 200 / 100 / 50 / Miss` 及 MA 比值 |
| **Mod 显示** | `plugins/mod-display` | 支持文字描述、osu!stable 默认图标或皮肤图标（缺失时自动回退默认图标） |
| **UR 显示** | `plugins/ur-display` | 实时 Unstable Rate、变速换算 UR 与平均打击偏移 |
| **打击分布** | `plugins/hit-error-scatter` | 时间 vs 打击偏移散点图，按判定着色并绘制 OD 判定线 |
| **歌曲难度分析** | `plugins/map-analyser` | 复刻 [LeoBlackMT/osumania_map_analyser](https://github.com/LeoBlackMT/osumania_map_analyser)，展示 Sunny Rework 星数、RC/LN 估测段位（4K/6K/7K/10K）、Top-5 键型聚类占比与难度曲线 |
| **按键情况绘制** | `plugins/key-visualizer` | 参考 [Mania-Visualization-Project/ManiaRTRender](https://github.com/Mania-Visualization-Project/ManiaRTRender)，支持**窗口模式**（顶部向底部滚动）与**轨道模式**（直接对齐谱面时间轴与 SV 绘制在轨道上）；支持**实心填充 / 空心长方形**样式、边框粗细、颜色、透明度与判定标记 |

---

## 项目结构与插件开发规范

```text
.
├── app.py                  # 启动入口（CLI 参数解析、启动服务与独立窗口）
├── start.bat               # Windows 快捷启动脚本
├── requirements.txt        # Python 依赖声明
├── om_renderer/            # 核心引擎包
│   ├── analyser.py         # 谱面分析与键型聚类入口
│   ├── sunny_rework.py     # Sunny Rework 星数算法（NumPy 向量化实现）
│   ├── dan_tables.py       # 4K/6K/7K/10K RC/LN 段位阈值与估算
│   ├── beatmap.py          # .osu 谱面、TimingPoint、SV 与物件解析
│   ├── replay.py           # .osr 二进制与 LZMA 帧解析
│   ├── simulator.py        # ScoreV1/ScoreV2 模拟与二分时间索引查询
│   ├── skin.py             # skin.ini 解析、@2x 资源加载与默认皮肤回退
│   ├── native_renderer.py  # osu!stable 帧渲染器、HUD、结算页与轨道覆盖层
│   ├── builtin_plugins_renderer.py  # 7 个内置插件的原生高速渲染器
│   ├── audio.py            # BGM 变速变调与自定义/皮肤音效混音
│   ├── video_exporter.py   # 多线程 + 异步 FFmpeg 视频导出管线
│   ├── osu_dir.py          # osu!.db 与目录扫描及增量索引缓存
│   ├── plugin_manager.py   # 插件发现、.zip 导入与配置持久化
│   ├── plugin_compositor.py# 第三方外置 tosu 插件 Headless CDP 合成器
│   ├── tosu_protocol.py    # tosu v2 / precise / gosumemory 数据结构构建
│   ├── gpu.py              # FFmpeg 硬件编码器与 OpenCL 检测
│   ├── config.py           # 配置文件读写、字体及工具路径探测
│   ├── sample_generator.py # 一键示范测试环境生成器
│   └── server.py           # Flask + Sock API 服务与扫描任务管理
├── plugins/                # 内置与外部导入插件根目录
└── web/                    # Material Design 3 前端控制台
```

### 外置 tosu 插件规范（`plugins/<plugin-id>/`）
- `index.html`（必需）：插件前端入口，可连接 `ws://127.0.0.1:24050/websocket/v2`、`.../precise` 或 `/ws`。
- `metadata.txt`（可选/tosu 标准）：声明 `Name`、`Author`、`Resolution`、`Description`。
- `settings.json`（可选/tosu Settings API 标准）：声明可在控制台实时编辑的表单项（`checkbox`、`options`、`number`、`color`、`text`）。
- `manifest.json`（可选扩展）：补充默认窗口位置、宽高、透明度与结果页可见性等元数据。
