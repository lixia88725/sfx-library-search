# Sound Library

本仓库同时是音效素材检索 Skill 和独立网站。`web/` 是完整的正式网站代码，而非删减试用版；网站的配置、功能和运行方式以 [web/README.md](web/README.md) 和代码为准。网站可脱离 Hermes 使用；实际部署、数据迁移和公开访问都需要另行授权。

程序在本机运行，素材可以在本机磁盘，也可以在已挂载且有读取权限的 NAS 或服务器共享文件夹。索引和缓存建议放本机磁盘。选好素材根目录后，无需先把整库复制到本机。

代码与文档使用 [MIT 许可证](LICENSE)。本仓库不分发模型权重、FFmpeg 二进制或素材。[CLAP2-S 模型](https://huggingface.co/laion/clap2-small-audioxl-s1B)（Apache-2.0）、[OpenCLIP](https://github.com/mlfoundations/open_clip)（MIT）、[FFmpeg](https://ffmpeg.org/legal.html)（依构建而定）和另行安装的依赖及翻译模型各遵其自身许可。工具许可不授予音频素材的再分发权。

![Sound Library 网页：左侧是最近清单，右侧是铃声搜索结果、可点击的波形和原件下载按钮](assets/sound-library.png)

*使用演示音频的实际界面：点击波形试听，勾选条目后按原文件名下载。*

## 首次安装与运行

先确认 `python3.12 --version` 和 `ffmpeg -version` 可用：FFmpeg 是网页试听所需的系统程序，不由 pip 安装。下面在仓库根目录执行；首次下载 Python 包和模型需要网络，日常英文搜库不需要联网或 API Key。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
mkdir -p private
# 仅首次安装：保留已有配置
cp -n config.example.json private/config.json
```

在配置里填写素材根目录和新的索引路径。先完成下方的 fetch-model、build 和 search，然后在同一环境运行 `SFX_CONFIG="$PWD/private/config.json" python -I -u web/service.py`。默认样板网址为 `http://127.0.0.1:18763/`。先输入英文声音描述，试听后下载原件；中文离线翻译需另配翻译模型和环境，DeepSeek 改写需自己的 Key。试用只需本机模式，不要把私有监听器直接映射到公网；只接入自己信任的素材目录、索引和状态数据库。

## 可移植索引工具

[建索引指南](references/indexing.md) 介绍独立 CLAP2-S CLI、小样本测试、模型缓存和 NPZ 格式。复制 `config.example.json` 到本地私有位置，填写自己有权处理的素材目录、索引路径与模型缓存；网页与 CLI 可以共用此配置：相对路径按配置文件目录解析，`state_dir` 和 `port` 仅供网站使用。准备单独的 Python 环境并安装 `requirements.txt`，按指南下载模型和建库。模型需遵守其自身许可；安装、首次下载和大量索引需要网络、空间和计算资源。不要覆盖唯一可用索引。

```sh
python scripts/search.py --config private/config.json fetch-model
python scripts/search.py --config private/config.json build
python scripts/search.py --config private/config.json search 'footsteps running' --limit 3
```

CLI 只读素材，搜索输出是模型候选而非复听结论。网站与 CLI 的接线、配置或兼容性须以网站实现和实际验收为准，不因格式相同就推断完成集成。

## 私有资料与发布

`private/owner/` 可保存站主运行流程和兼容旧入口的脚本；没有该目录也可使用公开的索引 CLI。`scripts/search.py` 的旧式位置参数接口仅在安装了私有旧脚本时可用，缺失时给出明确提示。绝不复制或提交凭据、个人地址、原始素材、索引、运行数据、缓存或模型。发布前检查实际 Git 文件清单和内容，以及代码、依赖、模型的许可证；忽略规则不能清除已经跟踪的文件或历史。
