# Sound Library

用声音描述搜索自己的音效库。输入“反复响起的铃声”，在波形上点击试听，勾选喜欢的片段，最后从素材栏下载完整原件。音频可以放在本机，也可以放在已经挂载的共享磁盘上。

![Sound Library 首页，戴耳机的小熊趴在搜索框上](assets/home.png)

- **本地检索**　用 CLAP2-S 在本机建索引，直接输入英文即可搜索。加装中译英模型后，中文也能离线搜。
- **Agent 搜索**　可选接入 DeepSeek。先给出三个声音方向，选择其一后，只检索这个方向。也可以随时按原文搜索。
- **试听和整理**　点击波形定位，浏览文件夹，固定清单，跨清单勾选素材，分享试听链接。可选按音频内容合并重复结果。
- **接入自己的 Agent**　网页提供安装指令。Agent 可以生成清单、读取已选素材、按需下载原件，无需接入网页的 DeepSeek 服务。

## 用三段演示音频跑通

准备 **Python 3.12** 和可执行的 **FFmpeg**，把 FFmpeg 加入 PATH。下载并解压源码，在包含本文件的目录打开终端。首次安装需联网下载依赖和模型。以下步骤用程序生成三段 WAV，无需提供素材或 API 密钥。

### 1. 创建独立环境

macOS 或 Linux

```sh
python3.12 -m venv .venv
. .venv/bin/activate
```

Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Windows 若限制脚本运行，可跳过激活，把后面各条命令开头的 `python` 换成 `.\.venv\Scripts\python.exe`。

### 2. 安装并建库

```sh
ffmpeg -version
python -m pip install -r requirements.txt
python -m pip check
python scripts/setup.py demo
python scripts/search.py --config private/config.json fetch-model
python scripts/search.py --config private/config.json build
python scripts/search.py --config private/config.json search "a bell ringing repeatedly" --limit 3
```

`demo` 创建 `private/config.json` 和独立的演示素材目录，遇到同名配置或目录会停止。模型下载约 416 MB。建库成功时可看到 `indexed_files` 为 3、`indexed_windows` 为 6。搜索输出包含文件名、起止时间和相似度。

### 3. 可选，启用中文离线搜索

```sh
python -m pip install -r requirements-zh.txt
python scripts/setup.py translation
python -I web/translate_query.py "反复响起的铃声"
```

下载的 Argos 中译英 1.9 模型会校验 SHA-256，存放在 `private/translation`。如已有对应的模型包，使用 `python scripts/setup.py translation --archive 文件路径`。跳过这一步时，请用英文做本地搜索。

### 4. 启动网站

```sh
python -I -u web/service.py
```

看到 `Sound Library ready` 后打开 [http://127.0.0.1:18763/](http://127.0.0.1:18763/)，输入 `a bell ringing repeatedly`。装好中文翻译后也可输入“反复响起的铃声”。点击第一条的波形试听，点击下载图标取回 WAV。按 Ctrl+C 停止。下次只需激活环境再启动网站。

![演示库的中文搜索结果，依次为铃声、噪声和低鸣](assets/sound-library.png)

## 换成自己的音效库

如果从零开始使用自己的素材，在第 2 步把 `demo` 替换成 `init`，生成配置后先编辑再建库。已经跑过演示的用户，请先停站，直接编辑 `private/config.json`，保留已下载的模型。

| 配置字段 | 示例 | 用途 |
| --- | --- | --- |
| `library_root` | `my-audio` | 指向有权使用的音频目录，可填绝对路径 |
| `index_path` | `index/my-sounds.npz` | 选择一个尚不存在的索引文件 |
| `state_dir` | `my-web-state` | 每个库单独保存清单、素材栏和试听缓存 |
| `model_cache` | `models` | 复用已下载的检索模型 |

相对路径以配置文件所在目录为基准。Windows 路径可用正斜杠。把索引、模型和缓存放在素材目录之外的本地磁盘上。确认目录只含可供访问者浏览和下载的素材。

```sh
python scripts/search.py --config private/config.json build
python -I -u web/service.py
```

建库支持 WAV、FLAC、AIF、AIFF 和 OGG。文件夹浏览还可显示 MP3、M4A 等文件，未建索引的音频不会出现在语义检索里。建库只读原件，耗时和内存随音频总时长增加。建议先选小目录试跑。素材有增删或替换时，选择新的索引文件重新建库，避免覆盖旧版本。详见[索引格式与大库注意事项](references/indexing.md)。

## 部署和隐私

默认仅本机可访问，英文检索和已配置的本地中译英无需云端服务。**网站没有账号登录和 HTTPS，请勿直接暴露到公网。** 允许访问站点的人可以浏览目录、下载原件、查看共享清单。请先阅读[部署说明](web/README.md)，再决定是否开放给可信局域网。

- [配置 DeepSeek、离线检索和 Agent](web/README.md#agent-和-deepseek)
- [局域网部署与数据边界](web/README.md#可信局域网)
- [内容去重、迁移和故障排查](web/README.md#音频内容去重)
- [Agent 接口与示例](references/agent.md)

请勿提交 `private/`、本机配置、密钥、音频、索引、模型、清单数据库或缓存。仓库提供了忽略规则，已经被 Git 跟踪的文件和历史记录仍需另行检查。

## 测试与许可

```sh
python -m unittest discover -s tests -v
```

单元测试会创建独立临时目录，使用合成数据。有 FFmpeg 时才会运行试听测试。代码和文档沿用 [MIT 许可证](LICENSE)。本仓库不附带音频、模型权重或 FFmpeg 二进制。请分别查阅 [CLAP2-S](https://huggingface.co/laion/clap2-small-audioxl-s1B)、[OpenCLIP](https://github.com/mlfoundations/open_clip)、[Argos 翻译模型](https://github.com/argosopentech/argospm-index)、[FFmpeg](https://ffmpeg.org/legal.html) 和其他依赖的许可。使用者自行确认素材使用和分发权限。
