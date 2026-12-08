---
name: sfx-library-search
description: "Use when searching, sharing or auditing the SFX library."
version: 1.1.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [audio, sfx, search, nas]
    related_skills: [sfx-production]
---
# 素材库检索

从已有录音中找声音，不用生成物冒充原录音。明确动作翻成可听描述；心理目标才拆成若干有区别的声音方向。不要给未指定的脚步擅加鞋底或地面材质。按片段排序是模型候选，不是复听或精确事件边界；有无实际试听须明确。交付时保留原件、原名、扩展名与字节内容，清单保留顺序和源入出点。

首次安装：先读 `README.md`，确认 Python 3.12、FFmpeg、Python 依赖和可用端口，再按 `references/indexing.md` 用合成样本建库并搜索；网页试听、原件下载也通过后再接实际素材。基础英文检索不需要 API Key、Tailscale 或 Hermes。

`web/` 是完整网站代码，不是精简试用版；操作前查看该目录自身说明。独立索引 CLI 与环境见 `references/indexing.md`；新索引先另存验证，勿覆盖唯一可用索引。`scripts/search.py --config ...` 走可移植 CLI；旧的 `build/search --root ...` 接口仅在站主提供私有旧脚本时可用。

若本机存在 `private/owner/`，遇到下列事项时读取对应私有说明，遵循已保存的具体部署和用户偏好；不存在时使用公开说明，不猜测私人路径、服务或权限。`private/` 是本地私有资料，不应分发或提交。

| 事项 | 公开入口；可选站主说明 |
|---|---|
| 试听清单、下载与回归 | `references/audition-delivery.md` |
| 访客链接 | `references/guest-access.md`；仅明确要求时开通，确认授权及过期，状态查询不启用公网 |
| 站主离线索引、审计、重复文件 | `references/local-index.md`、`references/library-audit.md`；审计不等于授权删除 |
| 网页交互、查询优化与凭据 | `references/interface-contract.md`、`references/query-optimization.md`；密钥不经聊天、URL 或日志传输 |

日常维护只改 Hermes 实际加载的那一份：用 `skill_view` 取 `skill_dir`，与 `git -C "$skill_dir" rev-parse --show-toplevel` 和正式进程的网站入口核对。正式站运行这份仓库里的完整网站；旁路验收只用一次性副本、独立端口和数据，不另养开发版或精简公开版。改后从用户原书签验证实际交互，再用 `git status --short`、`git diff` 或 `git diff --cached` 核对同一仓库里的改动；正式切换与推送分别授权。换部署入口或判断能否上 GitHub 时，按 `references/audition-delivery.md` 选对应验收：原书签可用不等于陌生机器能安装，工作区已修复也不等于拟推送提交已修复。

不主动开放公网、迁移素材、切换正式服务或上传代码。分享网址不等于授予下载原件或管理权限。
