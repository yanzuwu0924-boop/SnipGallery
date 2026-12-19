"""Local configuration. Never writes into the screenshot directory."""
import json
import math
import os
import tempfile
from pathlib import Path

PORT = 8765
DEFAULTS = {
    "screenshot_folder": "",
    "port": PORT,
    "scan_interval": 0.5,
    "settle_seconds": 0.35,
    "show_all_images": True,
    "max_images": 200,
    "max_image_mb": 32,
    "preferred_adapter": "",
}


def config_path():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base if base else Path.home() / ".config") / "SnipGallery" / "config.json"


def validate(raw):
    if not isinstance(raw, dict):
        raise ValueError("配置必须是 JSON 对象。")
    out = {**DEFAULTS, **{k: v for k, v in raw.items() if k in DEFAULTS}}
    if out["port"] != PORT or isinstance(out["port"], bool):
        raise ValueError("本程序的服务端口固定为 8765。")
    if not isinstance(out["show_all_images"], bool):
        raise ValueError("show_all_images 必须是 true 或 false。")
    for key, low, high in [("scan_interval", 0.2, 5), ("settle_seconds", 0.2, 10),
                           ("max_images", 1, 1000), ("max_image_mb", 1, 128)]:
        x = out[key]
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not low <= x <= high:
            raise ValueError(f"{key} 必须在 {low} 到 {high} 之间。")
    for key in ["max_images", "max_image_mb"]:
        if not isinstance(out[key], int):
            raise ValueError(f"{key} 必须是整数。")
    for key in ["screenshot_folder", "preferred_adapter"]:
        if not isinstance(out[key], str):
            raise ValueError(f"{key} 必须是字符串。")
    return out


def load(path):
    if not path.exists():
        return dict(DEFAULTS)
    return validate(json.loads(path.read_text(encoding="utf-8-sig")))


def save(path, config):
    config = validate(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def accessible_folder(value):
    if not value:
        raise ValueError("请先选择 Snipaste 保存截图的文件夹。")
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError("所选路径不是文件夹。")
    # Opening scandir tests directory access without creating a probe file.
    with os.scandir(path) as entries:
        next(entries, None)
    return path


def ensure_folder(config, picker, report=print, force=False):
    while True:
        # An unset path is the normal first-run flow, not an unavailable folder.
        if not force and config["screenshot_folder"]:
            try:
                config["screenshot_folder"] = str(accessible_folder(config["screenshot_folder"]))
                return True
            except (OSError, ValueError) as e:
                report(f"截图目录不可用：{e}；请重新选择。")
        selected = picker()
        if selected is None:
            return False
        config["screenshot_folder"] = selected
        force = False
