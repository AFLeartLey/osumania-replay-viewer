# Windows 桌面版

双击从 [GitHub Releases](https://github.com/AFLeartLey/osumania-replay-viewer/releases) 下载的 `OMReplayRenderer-*.exe` 或本地构建的 `dist/OMReplayRenderer.exe` 即可打开内嵌窗口。单文件包含 Python、渲染依赖、FFmpeg、转谱工具和七个内置插件。首次启动会解包到系统临时目录，请预留足够空间。窗口关闭后本地服务随之退出，请等待导出完成再关闭窗口。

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

打包脚本和 CI 直接使用 [assets/icon.ico](assets/icon.ico)。修改图标时，在安装了 Pillow 的环境中运行 `python assets/make_icon.py`，可重新生成九种尺寸的 ICO、`web/favicon.png` 和深浅背景预览图 `build/icon-preview.png`。

## 持续集成与发布（CI / Release）

推送到任意分支、提交或更新拉取请求、推送 `v*` 标签或手动运行时，[Windows desktop](.github/workflows/build.yml) 会在 Windows x64 上构建。工作流使用 Python 3.14 和 `requirements-build.txt`，先按 `Cargo.lock` 编译转谱工具，再运行 Python 单元测试和四种语言的翻译检查。通过后，`build.ps1` 打包并运行 `--smoke-test`。自检失败会中止发布。

CI 使用 [FFmpeg 8.0.1 Essentials](https://github.com/GyanD/codexffmpeg/releases/tag/8.0.1)，解压前核对工作流中固定的 SHA-256。构建成功后，可在该次运行的 **Artifacts** 下载压缩包，保留 14 天。包内包含以提交哈希前 8 位命名的 EXE 和 `SHA256SUMS`。在下载目录运行 `Get-FileHash .\OMReplayRenderer-*.exe -Algorithm SHA256`，将结果与 `SHA256SUMS` 中对应文件的哈希比对。

### 发布桌面版

以下两种方式都会生成发布草稿。版本号写入程序的启动日志，本地默认显示 `dev`。

1. **推送标签**　在待发布的提交上创建并推送 `vX.Y.Z` 标签，例如依次运行 `git tag v1.2.3` 和 `git push origin v1.2.3`。
2. **手动运行**　工作流合入默认分支后，打开 **Actions → Windows desktop → Run workflow**，选择待发布的分支，在 `tag` 中填写尚未使用的版本号（如 `v1.2.3`）。留空只构建，不生成草稿。

构建成功后，在 **Releases** 打开草稿，核对目标提交、版本号、自动生成的发布说明、EXE 和 `SHA256SUMS`，确认无误后点击 **Publish release**。工作流仅在创建草稿的任务中授予 `GITHUB_TOKEN` 写入权限，无需额外配置密钥。

## 本地数据与反馈

桌面版将数据保存在 `%LOCALAPPDATA%\OMReplayRenderer`，与源码版的仓库配置相互独立。

- `config.json` 保存设置。FFmpeg 路径留空即可使用内置版本。
- `outputs` 是默认视频目录。`.cache` 保存谱面索引，`webview` 保存浏览器数据。
- `plugins` 存放插件。内置插件文件随每次启动更新，自定义插件请使用独立目录名。
- `logs` 保留最近约 10 次启动记录。启动异常弹窗会显示日志路径。提交问题时请提供复现步骤、所用 Mod、编码器、错误提示和相应日志，并先检查其中的个人路径和用户名。

Windows 下默认禁用 OpenCV 的 OpenCL 运行时，以规避部分驱动关闭窗口时发生的退出错误。FFmpeg 硬件编码仍可正常探测和使用。
