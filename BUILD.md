# Windows 桌面版

运行 `dist/OMReplayRenderer.exe` 即可打开内嵌窗口。单文件包含 Python、渲染依赖、FFmpeg 和七个内置插件。首次启动会解包到系统临时目录，请预留足够空间。窗口关闭后本地服务随之退出，请等待导出完成再关闭窗口。

桌面版需要 Microsoft Edge WebView2 运行时和 .NET Framework 4.6.2 或更高版本。若系统缺少运行时，可从 [Microsoft WebView2](https://developer.microsoft.com/microsoft-edge/webview2/) 安装 Evergreen Runtime。使用外置 HTML 插件导出视频时还需要 Chrome 或 Edge。

## 从源码构建

ScoreV2 的 osu!standard 转谱使用 Rust 工具 `mania-convert`。安装支持 2024 edition 的稳定版 Rust 和 Cargo 后，打包脚本会自动编译并包含该工具。直接运行 Python 源码时，可在项目根目录单独编译。原生 mania 谱面无需运行转谱工具。

```powershell
cargo build --locked --release --manifest-path native/mania-convert/Cargo.toml --target-dir build/native
```

在 Windows x64 上准备 Python 3.14 和可独立运行的静态版 `ffmpeg.exe`。脚本依次查找指定路径、仓库根目录和 PATH。首次构建需要联网安装依赖。

```powershell
.\build.ps1 -Python C:\Python314\python.exe -FFmpeg D:\tools\ffmpeg.exe
```

脚本创建独立环境 `build/packenv`，在 `dist` 下生成单个无控制台 EXE。依赖无变化时可用 `.\build.ps1 -SkipInstall` 复用环境。构建会自动运行一次隐藏窗口自检，确认内置 FFmpeg 可执行、示范回放可预览并导出半秒切片、WebView2 能加载渲染按钮。自检的数据和日志写入 `build/smoke/OMReplayRenderer`。构建时请先关闭正在运行的旧版 EXE。

构建脚本只打包列出的内置插件，避免携带个人导入的插件。发布前请保留所用 FFmpeg 版本的构建信息、许可证和对应源码获取方式，并核对第三方组件的分发要求。

## 本地数据与反馈

桌面版将数据保存在 `%LOCALAPPDATA%\OMReplayRenderer`，与源码版的仓库配置相互独立。

- `config.json` 保存设置。FFmpeg 路径留空即可使用内置版本。
- `outputs` 是默认视频目录。`.cache` 保存谱面索引，`webview` 保存浏览器数据。
- `plugins` 存放插件。内置插件文件随每次启动更新，自定义插件请使用独立目录名。
- `logs` 保留最近约 10 次启动记录。启动异常弹窗会显示日志路径。提交问题时请提供复现步骤、所用 Mod、编码器、错误提示和相应日志，并先检查其中的个人路径和用户名。

Windows 下默认禁用 OpenCV 的 OpenCL 运行时，以规避部分驱动关闭窗口时发生的退出错误。FFmpeg 硬件编码仍可正常探测和使用。
