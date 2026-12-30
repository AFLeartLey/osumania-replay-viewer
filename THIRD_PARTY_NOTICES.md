# Third-party notices

This project is licensed under GPL-3.0 (see `LICENSE`). The components below keep their own licenses.

## FFmpeg (bundled in the released EXE)

Release builds include `ffmpeg.exe` from the FFmpeg 8.0.1 "essentials" build by Gyan Doshi, licensed under GPL-3.0.

- Binary: https://github.com/GyanD/codexffmpeg/releases/tag/8.0.1
- FFmpeg source: https://github.com/FFmpeg/FFmpeg/tree/n8.0.1
- Build configuration and the versions of the linked libraries: the `README.txt` shipped with the binary (also packed inside the EXE under `ffmpeg-licenses`) and https://www.gyan.dev/ffmpeg/builds/

If you cannot obtain the corresponding source from these links, open an issue in this repository.

## ManiaMapAnalyser

By LeoBlackMT, MIT. See `web/vendor/mania-patterns/LICENSE`.

## mania-convert dependencies

The Rust crates used by the converter are listed with their licenses in `native/mania-convert/NOTICES.txt`.

## Python packages

The EXE also contains the Python runtime and the packages in `requirements-build.txt` with their dependencies, each under its own license.
