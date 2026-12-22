"""Resolve paths against the private config and limit the listener to a trusted network."""

import json
import os
import shutil
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path


def load(path):
    if not path.is_file():
        raise ValueError("请先将 config.example.json 复制到 private/config.json。")
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg.setdefault("port", 18763)
    cfg.setdefault("host", "127.0.0.1")
    cfg.setdefault("allowed_network", "127.0.0.1/32")
    cfg.setdefault("ffmpeg", "ffmpeg")
    cfg.setdefault("state_dir", "web-state")
    cfg.setdefault("translation_model", "translation")
    cfg.setdefault("deepseek_model", "deepseek-flash")
    host = IPv4Address(cfg["host"])
    network = IPv4Network(cfg["allowed_network"])
    local_ranges = ("127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if host not in network or not any(
        network.subnet_of(IPv4Network(r)) for r in local_ranges
    ):
        raise ValueError(
            "请指定本机回环地址或私网地址，并将 allowed_network 设为包含该地址的可信子网。"
        )
    if not isinstance(cfg["port"], int) or not 1024 <= cfg["port"] <= 65535:
        raise ValueError("port 应在 1024 到 65535 之间。")
    for key in (
        "library_root",
        "index_path",
        "model_cache",
        "state_dir",
        "translation_model",
    ):
        cfg[key] = str((path.parent / Path(cfg[key]).expanduser()).resolve())
    cfg["store"] = cfg["state_dir"]
    cfg["source_root"] = cfg["library_root"]
    return cfg, network


def validate(cfg):
    library = Path(cfg["library_root"])
    if not library.is_dir():
        raise ValueError("找不到素材目录，请检查 library_root。")
    if any(
        Path(cfg[k]).is_relative_to(library)
        for k in ("state_dir", "index_path", "model_cache")
    ):
        raise ValueError("请将索引、缓存和状态目录放在素材目录之外。")
    if not Path(cfg["index_path"]).is_file():
        raise ValueError("找不到索引。请按 README 先执行 fetch-model 和 build。")
    if not shutil.which(cfg["ffmpeg"]):
        raise ValueError(
            "找不到 FFmpeg，请安装后加入 PATH 或填写可执行文件的绝对路径。"
        )


try:
    config_file = (
        Path(
            os.environ.get(
                "SFX_CONFIG",
                Path(__file__).resolve().parents[1] / "private/config.json",
            )
        )
        .expanduser()
        .resolve()
    )
    cfg, network = load(config_file)
    validate(cfg)
except (OSError, ValueError, KeyError, TypeError) as exc:
    raise SystemExit(f"配置错误 {exc}") from None
