# Sound Library web

Full private-listener application. Copy and adapt a JSON config, set `SFX_CONFIG` to its absolute path, then start `python -I -u web/service.py`. Defaults bind loopback only and leave guest access disabled. No web page or API exposes the local config.

Configuration keys: `base` contains `full-v1/active-sfx.npz` and `clap2/hf/hub` model cache; `store` holds lists.db, guest.sqlite3 and audio caches; `source_root` is a local directory or remote absolute directory, selected by optional `ssh_host` (SSH must be preconfigured with strict host keys). `aliases` is an optional deduplication CSV with columns 库内相对路径 and SHA256. Configure `translation_python` and `translation_model` for offline Chinese translation, `ffmpeg` for media, `port`, `ip` and `tailscale_cli` for the private listener. `guest_host` (host:port) and `guest_port` enable the separate loopback listener only; they do not configure or authorize a public proxy. Leave `guest_host` empty unless explicitly provisioning that listener. DeepSeek credentials remain under `~/.config/sound-library`.

Dependencies: numpy, torch, open_clip, huggingface_hub; ffmpeg; optional translation worker ctranslate2 and sentencepiece. The index/model and its schema must already exist; this service does not build them.
