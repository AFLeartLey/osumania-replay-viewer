**English** · [简体中文](README_zh.md)

# osu!mania Replay Video Renderer

The console supports **简体中文 / English / 日本語 / 한국어**.

Turn an osu!stable replay into a video using your local `.osr` file, `.osu` beatmap, and skin. Review judgements against the recorded score, jump to combo breaks, and adjust the key overlay without opening the game. Export the full song or a clip with FFmpeg.

![Neon Pulse 4K replay with a live preview and timeline on the left and gameplay and plugin controls on the right](docs/images/en/hero.webp)

[Screenshots](#screenshots) · [Features](#features) · [Installation](#installation) · [Walkthrough](#walkthrough) · [Plugin development](#plugin-development) · [Troubleshooting](#troubleshooting)

## Screenshots

These screenshots use the built-in **Demo Artist - Neon Pulse** beatmap and **DemoPlayer** replay. Click an image to view it at full size.

| Replays · Search and beatmap matching | Score · Recorded and simulated results |
| --- | --- |
| [![Replay list and preview player](docs/images/en/replays.webp)](docs/images/en/replays.webp) | [![Score comparison, six judgement types, and timeline markers](docs/images/en/score.webp)](docs/images/en/score.webp) |
| **Beatmap analysis · Patterns, subtypes, and skills** | **Visuals · Plugin controls and tosu imports** |
| [![Coordination, Chordstream, Density, and Jacky WC in the expanded analysis](docs/images/en/analysis.webp)](docs/images/en/analysis.webp) | [![Seven built-in plugin switches and import buttons](docs/images/en/plugins.webp)](docs/images/en/plugins.webp) |
| **Key visualizer · Lane overlay and markers** | **Export · Clip range and live progress** |
| [![Separate width and opacity controls for presses, releases, and judgements](docs/images/en/lines.webp)](docs/images/en/lines.webp) | [![CPU export with frame count, speed, time remaining, and Cancel export](docs/images/en/export.webp)](docs/images/en/export.webp) |
| **Settings · Language, appearance, and shortcuts** | **Results screen · Light theme** |
| [![Language selector and keyboard shortcuts in Settings](docs/images/en/settings.webp)](docs/images/en/settings.webp) | [![Results screen with all plugins disabled](docs/images/en/english.webp)](docs/images/en/english.webp) |

## Features

### Replays and preview

- **Local library** — The renderer reads `osu!.db`, scans `Songs/`, `Replays/`, `Data/r/`, and `Skins/`, and caches the index. It matches beatmaps by MD5 and checks `.osz` archives in `Exports/` for missing versions. Search by song, player, difficulty, or mod, filter for missing beatmaps, or open individual files.
- **Timeline** — Drag to seek, skip five seconds at a time, or cycle through selected judgements. Break, MISS, 50, and 100 are marked by default. In **Score**, choose categories and colors or click a marker in the list to start one second before the hit.
- **Playback** — Preview speeds from 0.25× to 2× multiply the replay’s mod rate. The preview plays the beatmap’s music. Preview speed and volume leave the export settings unchanged.
- **Appearance** — The renderer uses `skin.ini` and `@2x` assets for lanes, long notes, judgements, and combo. Sync scroll speed with stable or scale it with BPM. Adjust background brightness and blur, toggle the HP and hit error bars, and set results screen fades. The console offers four languages, light and dark themes, and a custom theme color.

### Scores, judgements, and beatmap analysis

**Score** shows the recorded grade, score, accuracy, and max combo alongside simulated PP, unstable rate (UR), and combo segments. It compares six judgements — MAX (300g), 300, 200, 100, 50, and MISS — and flags discrepancies. **Timeline judgements come from the simulation.** They can differ from the replay totals, even in the demo.

| Topic | How to read it |
| --- | --- |
| ScoreV1 and ScoreV2 | V1 combines the head and tail of each long note and has no fixed combo point total. V2 judges them separately. With a matching beatmap and complete recording, the renderer estimates combo points by subtracting accuracy points from the total. Rounding can affect the result. Otherwise it shows the simulated value. |
| HP and input gaps | For matching ScoreV2 replays, the renderer uses HP and input frames to infer a missing tap independently of the recorded score. If several candidates score identically at every event, it picks one by default. The original lane can remain ambiguous. |
| Reviewing inputs | If judgements differ, eligible replays offer **Check input gap** to find candidates that match the recording. Choose a candidate or **Keep original inputs**. The choice applies to both preview and export and leaves the `.osr` intact. |
| Difficulty and density | Expand **Beatmap analysis** for official and Sunny star ratings, estimated dan, OD, BPM, scroll velocity changes, tap and long note counts, long note ratio, and average and peak notes per second. |
| Patterns and skills | LeoBlackMT’s [ManiaMapAnalyser](https://github.com/LeoBlackMT/osumania_map_analyser) (MIT) runs offline. The console groups related patterns and shows up to five groups with available subtypes and percentages. Skill bars cover Chords, Jack, LN, Stamina, Stream, and Tech. |

The extra LN chordjack count measures consecutive pairs of long note chords. Each pair counts once if the chords share at least one lane and start within 250 ms of each other after playback rate adjustment.

### Plugins and key visualization

Under **Visuals → Plugins**, toggle individual plugins, choose **Enable all built-ins**, or select **Disable all**. Drag and resize plugin windows in the preview. Each has its own opacity and results screen visibility settings. Python draws all seven built-ins directly during export.

| Built-in plugin | What it shows |
| --- | --- |
| [PP counter](plugins/pp-counter) | Current PP, projected full combo and SS values, and star rating. |
| [Judgement stats](plugins/judgement-stats) | Live counts for all six judgements and the MA ratio (MAX / 300). |
| [Mods](plugins/mod-display) | Active mods as text, default icons, or skin icons. |
| [UR display](plugins/ur-display) | Unstable rate and average hit offset, including early and late timing. |
| [Hit error scatter](plugins/hit-error-scatter) | Hit offsets over time, colored by judgement. |
| [Beatmap difficulty](plugins/map-analyser) | Sunny star rating, estimated dan, main patterns, and a difficulty graph over time. |
| [Key visualizer](plugins/key-visualizer) | Hold durations per lane, judgement markers, and keys per second (KPS) in window mode. |

In **Window** mode, the key history scrolls in a separate panel with an adjustable time span. **On lanes** follows the beatmap’s lanes and scroll velocity changes. Place bars above or below the notes. Both modes support adjustable bar widths and **Solid** or **Outline** styles. Under **Markers**, set the width and opacity of **Press**, **Release**, and **Judgements** independently. Set a width to 0 to hide that line.

Add third-party tosu plugins with **Import ZIP** or **Import folder**. You can configure, disable, or delete them later. External HTML plugins run in iframes and require headless Chrome or Edge for video compositing.

### Audio and video export

- **Mods and mixing** — DT runs at 1.5×, HT at 0.75×, and NC at 1.5× with raised pitch. Adjust music and hitsound levels separately. The renderer looks for hitsounds in the beatmap first, then the skin, and synthesizes defaults for missing samples. Visual effects include HD, FI, FL, Mirror, and seeded Random.
- **Full songs and clips** — A clip includes its start time and excludes its end time. Score, combo, and stats accumulate from the start of the song. Mixing before trimming preserves sounds that cross the cut. External plugins also receive earlier frames, so clips near the end may take longer to prepare.
- **Encoding** — Choose a preset from 720p to 4K or enter custom dimensions. Frame rates range from 15 to 240 fps. Export to MP4, MKV, WebM, MOV, or AVI. **Advanced encoding** lets you choose CPU or GPU, encoder, encoding speed, and CRF or constant bitrate. Available combinations depend on hardware and FFmpeg. WebM defaults to VP9.
- **Progress and cancellation** — Settings lock during export. The console shows percentage, frame count, speed, and estimated time remaining. After **Cancel export**, wait for cleanup. The renderer writes a temporary file and replaces the destination only after success, so cancelling preserves any existing file.

## Installation

The renderer targets **Windows**. Use the desktop app, build it yourself, or run from source.

### Windows desktop app

Download `OMReplayRenderer-*.exe` from [GitHub Releases](https://github.com/AFLeartLey/osumania-replay-viewer/releases) and double-click it. The executable bundles Python, FFmpeg, the beatmap converter, and all seven built-in plugins. It requires Microsoft Edge WebView2 Runtime and .NET Framework 4.6.2 or later. Closing the window stops the local server, so let exports finish first. See [BUILD.md](BUILD.md) (Chinese) for build instructions, self-tests, and log locations.

### Running from source

| Dependency | Requirements |
| --- | --- |
| Python | 3.10 or later. We recommend the tested 3.14 x64 build. See [requirements.txt](requirements.txt). |
| FFmpeg | Required for mixing and encoding. Put `ffmpeg.exe` in the project root, add its directory to `PATH`, or set the executable path under **Settings → Program paths**. |
| Chrome or Edge | Optional for the console. The launcher prefers a standalone browser window and can use the default browser. Exporting external HTML plugins requires Chrome or Edge. |
| GPU | Optional. Install the appropriate drivers and an FFmpeg build with hardware encoding support. The renderer tests encoders such as NVENC, AMF, and QSV and falls back to the CPU if none work. |

From the project root, create a virtual environment and install the dependencies. You can use the environment without activating it.

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

Double-click `start.bat` or run the command below. The script uses `.venv` if available and falls back to the system `python`.

```powershell
.\start.bat
```

To run Python directly, choose one of these commands.

```powershell
# Start the local server and open the console
.\.venv\Scripts\python.exe app.py

# Start the server only, then open the printed URL in a browser
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 24050 --no-browser
```

The default address is <http://127.0.0.1:24050>. If the port is busy, the server tries the next two ports, then asks Windows for a free one. Use the URL printed in the terminal. Press `Ctrl+C` there to stop the server.

**Optional beatmap converter** — Native mania beatmaps work without a separate build. For ScoreV2 replays on converted osu!standard beatmaps, install Rust and Cargo with 2024 edition support as described in [BUILD.md](BUILD.md), then run the following command.

```powershell
cargo build --locked --release --manifest-path native/mania-convert/Cargo.toml --target-dir build/native
```

## Walkthrough

To try the renderer, click **Try a demo replay** on the welcome screen or **Settings → Load demo replay**. The app generates a 4K beatmap, replay, music, background, and skin. Skip to step 4.

1. **Choose a folder.** Click **Choose osu! folder** and select the osu!stable root containing `Songs`. You can also browse for the folder or paste its path in **Settings** at the top right.
2. **Scan the library.** Choosing a folder on the welcome screen starts a scan. If you changed the folder in **Settings**, click **Rescan**. Wait for **Scan complete**.
3. **Select a replay.** Search in **Replays** and click a result. Unmatched replays show “**Missing beatmap. Click to locate.**” Click the row to search for the matching difficulty or use **Browse .osu**. You can also use **Open file** to select a standalone `.osr` and locate its beatmap.
4. **Review the play.** Open **Score** to compare the recording with the simulation. Click judgement types to mark them on the timeline. Expand **Beatmap analysis** for pattern subtypes. If the app suggests a missing tap, choose the inputs to use for preview and export.
5. **Adjust the visuals.** Choose a skin and scroll speed under **Visuals → Lanes and skin**. Set up the background, results screen, and plugins. For example, open **Key visualizer**, set **Display mode** to **On lanes**, and adjust **Markers**.
6. **Set the range.** In **Export**, select **Full song** or **Clip**. Drag the timeline handles or move the playhead and press `I` and `O` to set the start and end. You can also click **Use playhead** or type a beatmap time such as `1:28.384`. Check the output duration shown below the range.
7. **Start the export.** Choose the resolution, frame rate, and format. Adjust music and hitsound levels. Check **Save to** and **File name**. Leave the name blank to generate it automatically. Expand **Advanced encoding** to switch between CPU and GPU. Click **Export video** or **Export clip**.
8. **Find the video.** When the export finishes, the full path appears at the bottom of **Export**. The default folder is `outputs/` in the project root when running from source, or `%LOCALAPPDATA%\OMReplayRenderer\outputs` in the desktop app.

### Keyboard shortcuts

These shortcuts work after you load a replay. See [views.js](web/js/views.js) for the list and [app.js](web/js/app.js) for key handling.

| Key | Action |
| --- | --- |
| `Space` | Play / pause |
| `←` / `→` | Seek backward / forward 5 s in beatmap time. Hold to keep seeking. |
| `[` / `]` | Jump to the previous / next selected marker, wrapping at either end. |
| `↑` / `↓` | Adjust the focused slider. |
| `←` / `→` with a clip handle focused | Move the handle by 0.1 s. |
| `I` / `O` | Set the clip start / end to the playhead. |
| `Home` | Go to the start of the timeline. |
| `Esc` | Return from element details to the element list in **Visuals**. |

## Plugin development

Use [Key visualizer](plugins/key-visualizer) as a reference. Give each custom plugin its own `plugins/<plugin-id>/` folder. The folder name is the plugin ID. Check for name conflicts before importing, as an import can overwrite an existing folder.

| File | Purpose |
| --- | --- |
| `index.html` | Required iframe entry point. Put it at the root of an imported folder. For ZIP files, the importer picks the shallowest entry point. |
| `manifest.json` | Optional. Use `name` and `description` for defaults and `names` and `descriptions` for translations. Layout options include `default_width`, `default_height`, `default_x`, `default_y`, `default_opacity`, and `default_show_on_results`. Omit `builtin: true` for external plugins. |
| `settings.json` | Optional array of form fields. Each has a `uniqueID`, `type`, `title`, and `value`. Supported types are `checkbox`, `options`, `number`, `color`, and `text`. Fields and options can each provide translations in `labels`. |
| `metadata.txt` | Optional tosu metadata such as name, author, description, and resolution. |

Language keys are `zh`, `en`, `ja`, and `ko`. For example, use `"names": {"en": "Key visualizer", "ja": "キー入力表示"}`. If the current language is missing, the plugin falls back to `name`. Field and option labels fall back to `title` and `label` respectively.

During preview and export, the host sends data to managed iframes in sync with the replay clock. Use the compatibility endpoints below or listen for `om:frame` and `om:settings` events. Read the frame bundle or settings from `event.detail`.

| WebSocket | HTTP snapshot | Data |
| --- | --- | --- |
| `/websocket/v2` | `/json/v2` | Beatmap, play state, mods, score, accuracy, combo, judgements, PP, and results |
| `/websocket/v2/precise` | `/json/v2/precise` | `currentTime`, per-lane `keys` states and counts, `hitErrors`, and `kps` |
| `/ws` | `/json` | Legacy gosumemory format |

`/api/settings/<pid>` returns the current plugin settings. `/api/calculate/pp` returns star rating and PP data for the active session. See [plugin_manager.py](om_renderer/plugin_manager.py), [server.py](om_renderer/server.py), and [tosu_protocol.py](om_renderer/tosu_protocol.py) for the fields.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| FFmpeg not found. Set its path in Settings. | Enter the full path to `ffmpeg.exe` in **Settings → Program paths**. In the desktop app, leave it blank to use the bundled copy. |
| CPU only. GPU unavailable. | Check your drivers and confirm that FFmpeg includes the relevant encoder, such as `h264_nvenc`, `h264_amf`, or `h264_qsv`. If the test encode fails, select **CPU**. |
| External tosu plugins require Chrome or Edge. | Set the browser executable path in **Settings** or disable external plugins. The desktop window’s WebView2 runtime cannot composite external plugins for export. |
| Missing beatmap or **Simulation differs from replay** | Verify the beatmap version and difficulty. In **Settings**, select **Skip osu!.db and scan Songs directly (slower)** and click **Rescan**, or choose the original `.osu` manually. Input gaps can cause discrepancies even with a matching beatmap. |
| Invalid clip. Choose start and end points within the timeline. | Keep both ends within the timeline and the start earlier than the end. Drag the handles again or enter `minutes:seconds.milliseconds`. |
| FFmpeg encoding failed | Check the error in **Export**. Try a short MP4 clip with H.264 on the CPU before switching to hardware encoding or another format. |

## Project layout

```text
app.py / start.bat        Entry point and Windows launcher
build.ps1 / BUILD.md      Windows desktop build script and instructions
assets/                   App icon and generation script
om_renderer/              Flask API, scanning, simulation, native rendering, audio and video export
native/mania-convert/     osu!standard beatmap converter for ScoreV2
web/
  js/                     Console logic
  locales/                Translations for four languages
  vendor/mania-patterns/  Bundled offline pattern analyzer
plugins/                  Built-in and imported plugins
tests/                    Unit tests, clip checks, and score audits
docs/images/              README screenshots, with English captures in en/
```

<details>
<summary>Development checks and score audits</summary>

Run the unit tests and the FFmpeg clip check from the project root. The clip check requires `ffmpeg` on `PATH`.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m tests.check_clip
```

After scanning, replace the sample index filename below with the actual file in `.cache/`. This command checks up to 50 no-mod replays and also works with the demo index.

```powershell
.\.venv\Scripts\python.exe -m tests.audit_scores .cache/your-index.json --limit 50 --mods NM
```

Choose mod combinations present in the index to avoid `No matching replays`. Replace `--mods NM` with `--all-v2` to select ScoreV2 replays. Use `--blind-life` to mask recorded score statistics before input inference. With `--compare-ppy`, the audit holds judgements and combo sequences fixed to compare scoring formulas without running lazer input processing. Each `reference_delta` is the recalculated score minus the recorded score. Use `--report` with a new JSONL file path.

</details>

## Acknowledgements

- [LeoBlackMT / osumania_map_analyser](https://github.com/LeoBlackMT/osumania_map_analyser) provides ManiaMapAnalyser. The bundled parser and pattern modules come from [this revision](web/vendor/mania-patterns/README.md).
- [Mania-Visualization-Project / ManiaRTRender](https://github.com/Mania-Visualization-Project/ManiaRTRender) inspired the key visualizer.
- Score verification references [ManiaScoreProcessor in ppy/osu](https://github.com/ppy/osu/blob/5da0a8a3b12da3073768612993667fd3555748d8/osu.Game.Rulesets.Mania/Scoring/ManiaScoreProcessor.cs). Thanks to the contributors to rosu-pp-py, FFmpeg, and tosu.

## License

This project is licensed under [GPL-3.0](LICENSE). Bundled third-party components, including FFmpeg and ManiaMapAnalyser, keep their own licenses. See [third-party notices](THIRD_PARTY_NOTICES.md).
