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

`web/` 是完整网站代码，不是精简试用版；操作前查看该目录自身说明。独立索引 CLI 与环境见 `references/indexing.md`；新索引先另存验证，勿覆盖唯一可用索引。`scripts/search.py --config ...` 走可移植 CLI；旧的 `build/search --root ...` 接口仅在站主提供私有旧脚本时可用。

若本机存在 `private/owner/`，遇到下列事项时读取对应私有说明，遵循已保存的具体部署和用户偏好；不存在时使用公开说明，不猜测私人路径、服务或权限。`private/` 是本地私有资料，不应分发或提交。

| 事项 | 公开入口；可选站主说明 |
|---|---|
| 试听清单、下载与回归 | `references/audition-delivery.md` |
| 访客链接 | `references/guest-access.md`；仅明确要求时开通，确认授权及过期，状态查询不启用公网 |
| 站主离线索引、审计、重复文件 | `references/local-index.md`、`references/library-audit.md`；审计不等于授权删除 |
| 网页交互、查询优化与凭据 | `references/interface-contract.md`、`references/query-optimization.md`；密钥不经聊天、URL 或日志传输 |

维护前用 `skill_view` 确认当前 profile 的 `skill_dir`，并核实它是单一仓库根；正式站应从该仓库的完整网站运行。旁路测试隔离端口和数据，不另养精简公开版。切换正式服务和推送代码分别授权。

不主动开放公网、迁移素材、切换正式服务或上传代码。分享网址不等于授予下载原件或管理权限。
