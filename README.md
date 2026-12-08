# Sound Library

本仓库同时是音效素材检索 Skill 和独立网站。`web/` 是完整的正式网站代码，而非删减试用版；网站的配置、功能和运行方式以 [web/README.md](web/README.md) 和代码为准。网站可脱离 Hermes 使用；实际部署、数据迁移和公开访问都需要另行授权。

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
