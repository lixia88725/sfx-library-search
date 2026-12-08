"""Load local configuration; no guest listener unless explicitly configured."""
import json, os
from pathlib import Path
root=Path(__file__).resolve().parent.parent
path=Path(os.environ.get('SFX_CONFIG', root/'private/config.json')).expanduser()
cfg={"base":str(root/'data/index'),"store":str(root/'data/runtime'),"port":8743,"ip":"127.0.0.1","tailscale_cli":"tailscale","source_root":str(root/'data/audio'),"ssh_host":"","aliases":"","ffmpeg":"ffmpeg","guest_host":"","guest_port":8750,"translation_python":str(root/'data/translation/bin/python'),"translation_model":str(root/'data/translation/model')}
if path.exists():
 with path.open(encoding='utf-8') as f: cfg.update(json.load(f))
 for key,dest in [('index_path','index_path'),('model_cache','model_cache'),('library_root','source_root'),('state_dir','store')]:
  if key in cfg: cfg[dest]=str((path.parent / Path(cfg[key]).expanduser()).resolve())
 if cfg.get('model_cache') and (Path(cfg['model_cache'])/'hub').is_dir():cfg['model_cache']=str(Path(cfg['model_cache'])/'hub')
