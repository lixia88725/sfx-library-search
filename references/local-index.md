# 离线索引

可移植建库、检索与依赖见 `references/indexing.md`。索引只覆盖实际成功收录的文件；先在独立目标验证，再考虑切换。搜索排序不是复听，索引和预览可能包含隐私数据。

如果存在 `private/owner/references/local-index.md`，其中记录站主已有的索引、环境和旧 CLI 程序；旧调用由 `scripts/search.py` 条件转发到 `private/owner/scripts/search.py`。无私有脚本时请使用 `--config` 的可移植接口，不猜测本机路径。
