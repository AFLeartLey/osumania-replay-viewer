"""osu!mania Replay Video Renderer (osu!stable faithful + tosu plugin ecosystem)."""

from pathlib import Path

_version_file = Path(__file__).with_name("version.txt")
__version__ = _version_file.read_text(encoding="utf-8").strip() if _version_file.is_file() else "dev"
