# 部署 Sound Library

[返回安装步骤](../README.md) · [配置样板](../config.example.json) · [索引格式](../references/indexing.md)

网站入口为 `python -I -u web/service.py`。默认读取项目根目录下的 `private/config.json`，可用环境变量 `SFX_CONFIG` 指向其他配置文件的绝对路径。命令行建库时仍需用 `--config` 指定同一文件。修改配置后重启服务。

## Agent 和 DeepSeek

这两个功能可以独立使用。

**外部 Agent**　点击右上角机器人，复制安装指令给能访问本站的 Agent。安装入口为 `/agent/install/SKILL.md`，会按当前服务地址生成内容。本地只需保留这个入口，完整的[操作手册](../references/agent.md)从 `/agent/SKILL.md` 读取。只要站点地址不变，更新手册无需重装。使用回环地址时，Agent 需要和网站运行在同一网络环境。更换地址或端口后请更新入口。

**网页魔法棒**　从服务进程的环境变量 `DEEPSEEK_API_KEY` 读取密钥。请使用自己的密钥，通过进程管理器或隐藏输入传入，避免写入源码、命令历史、网页或配置文件。项目不会自动读取 `.env`。可用下面的跨平台命令临时启动，密钥只在提示出现后输入。

```sh
python -I -c "import getpass, os, sys, subprocess; env = dict(os.environ, DEEPSEEK_API_KEY=getpass.getpass('DeepSeek API key > ')); sys.exit(subprocess.call([sys.executable, '-I', '-u', 'web/service.py'], env=env))"
```

有密钥时首次访问默认开启 Agent 搜索，用户可关闭开关，偏好和改写提示词保存在当前浏览器。开启后提交搜索会把当前描述和提示词发给 DeepSeek，可能产生费用。站点不会为改写请求附带音频、索引或历史清单。选择一个方向后，最多用三种英文表述在本机检索并综合排名。点击“按原文搜索”会跳过 DeepSeek，中文仍需要本地翻译模型。模型名在 `deepseek_model` 中配置，需支持现有请求格式。

没有密钥时默认使用普通搜索。如果希望整个站点只用本地检索，请确保服务进程没有继承同名环境变量。外部 Agent 使用哪家模型、如何处理返回的素材和清单，取决于用户自己的 Agent 配置。

## 可信局域网

默认值只开放本机的 `127.0.0.1`。确需多人使用时，先确认素材允许共享，再同时修改以下字段。

| 字段 | 填写内容 |
| --- | --- |
| `host` | 部署机实际持有的固定私有 IPv4 地址 |
| `allowed_network` | 包含部署机的可信 IPv4 子网，使用 CIDR 表示法，网络地址需对齐 |
| `port` | 一个可用的 1024 至 65535 端口 |

仅允许回环或私网范围。防火墙只向授权设备开放该 TCP 端口。浏览器使用启动时打印的完整 HTTP 地址，包括指定的 IP 和端口。程序检查客户端网段、Host 和 Origin。直接换成 localhost、域名或反代地址可能收到 403。不要配置公网端口转发。

- 站点按来源 IP 区分最近清单、固定项和素材栏。同机多浏览器、共享出口或代理可能共用一个身份。此机制只用于整理界面，无法验证用户身份。
- “大家在搜什么”会显示其他设备的近期搜索。移除记录会隐藏相应历史，已发出的分享链接仍可访问。清单、素材栏快照和浏览器提示词可能包含敏感文字，请避免输入客户信息。
- 有权访问站点的设备都能浏览素材目录、下载原件，也能使用配置好的云端改写额度。共享前请确认每台设备都可信。
- `state_dir` 含数据库、来源地址、清单、文件名和试听缓存。音频指纹报告、模型缓存、索引和服务日志也请按本机私有数据管理。备份前先停站。不同素材库应使用不同的状态目录。

## 音频内容去重

这是可选步骤。建库后可比较解码后的音频数据。网页会将一致的音频合并展示，保留原件和索引。首次分析需要读取库里的音频。

```sh
python web/audio_fingerprints.py --config private/config.json --cache private/fingerprints.sqlite --output private/index/sounds.npz.pcm.json
```

把输出路径换成实际 `index_path` 追加 `.pcm.json`。服务启动时自动读取同名报告。更换素材根目录后请重新生成。生成工具拒绝覆盖已有报告。

## 升级和排查

- **旧版迁移**　保留旧安装和私有数据备份，在新目录安装。可从旧配置复用 `library_root`、`index_path` 和 `model_cache`，前提是素材相对路径、音频内容、模型和索引格式一致。先用新的 `state_dir` 验证。旧版的访客代理、SSH 取件和本机凭据文件不在此版本中，请使用已挂载的素材目录和新配置。不要将两版代码直接叠放。
- **检查运行状态**　打开站点地址下的 `/health`，应看到 `ready` 为 true、`windows` 大于 0。模型下载中断时可重新执行 `fetch-model`。建库工具使用硬链接发布完整索引，建议把索引放在支持硬链接的本地磁盘。
- **找不到 FFmpeg**　检查 `ffmpeg -version`，或在配置的 `ffmpeg` 字段填可执行文件的绝对路径。若 SoundFile 无法加载，请确认当前系统可使用 libsndfile。
- **中文无法搜索**　按首页步骤安装可选依赖并运行翻译测试。自备模型时，`translation_model` 应指向含 `sentencepiece.model` 和 CTranslate2 的 `model/` 子目录的兼容模型包。
- **迁移离线机器**　可在联网环境预下载同版本的模型和依赖，完整迁移缓存目录，保留或正确展开其中的符号链接。只加载自己信任的配置、模型、数据库和索引。
