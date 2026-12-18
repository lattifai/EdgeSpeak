# EdgeSpeak Skills

[English](README.md) · **简体中文**

这里是 EdgeSpeak Agent Skills 的唯一维护源；后续开发与更新统一在 EdgeSpeak 主仓库中管理。

让任意支持 Agent Skills 的客户端获取已获授权的媒体、经 [EdgeSpeak](https://edgespeak.com) 在**本机**转录音视频，并把匿名说话人标签解析成有证据支持的真实姓名。EdgeSpeak 转录时音频不出设备。

## 安装

```bash
# 自动识别当前 agent
npx skills add lattifai/EdgeSpeak

# 或指定 agent
npx skills add lattifai/EdgeSpeak --agent claude-code
npx skills add lattifai/EdgeSpeak --agent cursor
npx skills add lattifai/EdgeSpeak --agent codex
```

### Claude Code 插件

本仓库同时是一个 Claude Code 插件市场，包含两个插件。在 Claude Code 会话里执行：

```
/plugin marketplace add lattifai/EdgeSpeak
/plugin install edgespeak@edgespeak
/plugin install edgespeak-extras@edgespeak
```

- `edgespeak` 包含转录、对齐、分句、卡拉 OK 字幕、翻译和说话人命名。
- `edgespeak-extras` 补充语音播报 (Broadcast)、为代码渲染视频配旁白并逐字卡点字幕，以及 YouTube 获取。它装在 `edgespeak` 之上。从 Claude 官方目录添加过 EdgeSpeak 的用户已经有核心 Skill，只需从本市场补装 `edgespeak-extras`，不要再装本市场的 `edgespeak`，否则同样的六个 Skill 会加载两遍。2026 年 9 月之前 `edgespeak` 插件包含全部八个 Skill；那时装过的用户请再装 `edgespeak-extras` 以保留它们。

请求合适时 Claude 会自动使用这些 Skill，也可以用 `/<插件名>:<skill-name>` 直接调用 (例如 `/edgespeak:edgespeak-transcribe`)。两个插件都跟随本仓库的提交更新：在 `/plugin` 的 **Marketplaces** 里为 `edgespeak` 开启自动更新，或手动先执行 `/plugin marketplace update edgespeak`，再执行 `/plugin update edgespeak@edgespeak` (以及 `/plugin update edgespeak-extras@edgespeak`)。

### Codex 插件

Codex 读取同一份插件市场文件，两个插件在终端里按同样的方式安装：

```bash
codex plugin marketplace add lattifai/EdgeSpeak
codex plugin add edgespeak@edgespeak
codex plugin add edgespeak-extras@edgespeak
```

这些 Skill 需要同一台机器上的 `edgespeak-cli`，所以只在 Codex 于你的电脑上工作时可用，云端任务里用不了。

### Antigravity 插件

Antigravity 把本仓库作为一个 `edgespeak` 插件安装，包含全部九个 Skill：

```bash
agy plugin install https://github.com/lattifai/EdgeSpeak
```

装完用 `agy plugin list` 确认显示九个 Skill。

### Gemini CLI 扩展

Gemini CLI 把本仓库作为 `edgespeak` 扩展安装，包含全部九个 Skill：

```bash
gemini extensions install https://github.com/lattifai/EdgeSpeak --ref main
```

保留 `--ref main`：本仓库还发布 App 版本，不加这个参数时 Gemini CLI 会安装最新 Release 的归档，而不是当前的 Skill。用 `gemini extensions list` 查看加载了哪些 Skill。

## 前置要求

大部分 Skill 调用 `edgespeak-cli` —— 一个自包含的本机转录与语音合成运行时，支持 **macOS Apple Silicon**、**Linux x86_64** 和 **Windows x64**。卡拉 OK Skill 优先使用已配置的 EdgeSpeak MCP 工具，并回退到同一个 CLI。本地运行时有以下几种获取方式：

- **macOS 和 Linux 自包含 CLI —— 无需桌面 App：**

  ```bash
  curl -fsSL https://edgespeak.com/install.sh | sh
  ```

  会把自包含运行时 (CLI + 本地引擎 + 依赖) 安装到 `~/.edgespeak/runtime`，并把 `edgespeak-cli` 软链进 `~/.local/bin` (PATH 自动配好)。Linux 上安装脚本会探测 NVIDIA GPU (经 `nvidia-smi`) 并自动安装匹配 GPU 代际的 CUDA 运行时，无 GPU 时回落 CPU 构建；可用 `EDGESPEAK_LINUX_PROFILE=cpu|cuda-legacy|cuda-modern|cuda-blackwell` 覆盖探测结果。运行时可在 `transcribe` / `align` / `segment` / `speech` 上用 `--device cpu|cuda|cuda:<N>|metal|auto` 选择计算后端 (仅 standalone 模式)。

- **Windows x64 自包含 CLI —— 无需桌面 App：** 在 PowerShell 中运行：

  ```powershell
  irm https://edgespeak.com/install.ps1 | iex
  ```

  默认安装 CPU 构建，并把 `edgespeak-cli` 加入用户 PATH，无需管理员权限。要在受支持的 NVIDIA GPU 上安装 CUDA 构建，先在同一窗口运行 `$env:EDGESPEAK_WINDOWS_ACCELERATOR = "cuda"`。驱动要求见 [CLI 安装](https://edgespeak.com/zh/docs/cli#install-windows)。

- **桌面 App：** 从官网安装 [EdgeSpeak](https://edgespeak.com)，它自带同一个 `edgespeak-cli`。

无论哪种方式，装完后验证一下：

```bash
edgespeak-cli --version
edgespeak-cli status
```

之后用 `edgespeak-cli update` 更新运行时 (重新拉取最新的自包含包)。

### 版本约定

每个 Skill 的 frontmatter 都带有自身的 `version`。会调用 EdgeSpeak 的 Skill 还带有 `minCliVersion` —— 它所要求的最低 `edgespeak-cli` 版本；不依赖 CLI 的 `edgespeak-translate`、`edgespeak-name-speakers` 和 `edgespeak-yt-download` 则省略该字段。如果 `edgespeak-cli --version` 低于要求，或 Skill 里写到的参数在本机 `--help` 中不存在，先跑 `edgespeak-cli update` 更新。

### 卡拉 OK Skill 的额外依赖

`edgespeak-karaoke` 会运行内置脚本并渲染视频，因此还需要：

- **Node.js 18 或更高版本。**
- **带 `libass` 编译的 FFmpeg**，以及 `ffprobe` —— 它是独立的可执行文件，同样需要在 PATH 中。
  样式预览和硬字幕都走 FFmpeg 的 `ass` 滤镜，该滤镜由 libass 提供；缺少它的 FFmpeg 会直接报
  `No such filter: 'ass'`。烧录到 MP4/MOV/MKV/TS 还需要 `libx264`；WebM 需要 `libvpx` 和 `libopus`。

`brew install ffmpeg` 以及主流 Linux 发行版的 ffmpeg 包都已包含上述组件。可以这样验证：

```bash
node --version                       # v18 或更高
ffprobe -version                     # 必须与 ffmpeg 一同存在
ffmpeg -filters   | grep -w ass      # ASS 渲染器
ffmpeg -encoders  | grep -w libx264  # H.264 输出
```

### 说话人命名、视频旁白与 YouTube 获取的额外依赖

- `edgespeak-name-speakers` 使用 Python 3.9 或更高版本及其标准库，不需要额外 Python 包。
- `edgespeak-video-voice` 的时间表转换脚本使用 Python 3.9 或更高版本及其标准库；可选的分块对齐流程还需要 FFmpeg。
- `edgespeak-yt-download` 使用较新的 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 以及 FFmpeg/ffprobe。YouTube 提取方式经常变化，请先检查 `yt-dlp --version`，并按 yt-dlp 当前官方说明安装或更新，不要依赖过旧的系统软件包。

## 激活

首次使用需要登录激活。登录官网并批准本机，同步账户的 Free、订阅或历史买断方案；Free 无需先购买。

```bash
# 登录后在官网批准本机
edgespeak-cli login

# 本机没有浏览器时，打印登录链接
edgespeak-cli login --no-browser

# 已有授权 Key 时也可直接激活
edgespeak-cli activate <KEY>
```

`login` 等待官网批准后，将账户授权保存到本机。`--no-browser` 只打印登录链接，不打开浏览器；`--json` 输出激活后的授权状态。本机已有买断授权时，请登录购买该授权的账户：不同 Key 会被拒绝，不会静默替换现有权益。历史买断权益保留。

不再为注册或匿名设备发放七天授权。新版 CLI 移除旧的匿名激活命令；旧客户端调用已停用接口会收到 HTTP 410。旧凭据仍显示试用时，请通过 `login` 同步真实账户方案，不要据此认定它就是你的购买账户。

`<KEY>` 是你已有的授权 Key（以 `ES-` 开头，来自 [edgespeak.com](https://edgespeak.com)）。激活会联网一次，用 Key 换取签名凭据并保存到本机。也可通过 `--stdin` 传 Key（避免进入 shell 历史）或使用环境变量 `EDGESPEAK_LICENSE_KEY`。随时运行 `edgespeak-cli status` 查看方案、离线缓存窗口和锁定原因；订阅与设备在账户页管理，不要反复尝试已停用的匿名激活入口。

无人值守或离线机器：先用 `edgespeak-cli models download --all` 预下载默认的转录 / 对齐 / 分句模型 (仅 standalone —— 需先退出 EdgeSpeak App)，买断授权随后可 `edgespeak-cli offline enable` 完全离线工作。

## 包含的 Skill

| Skill | 插件 | 能力 |
|-------|------|------|
| [`edgespeak-yt-download`](edgespeak-yt-download/SKILL.md) | `edgespeak-extras` | 用保守的串行请求与安全的 Cookie 处理，下载已获授权的 YouTube 视频、音频、字幕或公开元数据 |
| [`edgespeak-transcribe`](edgespeak-transcribe/SKILL.md) | `edgespeak` | 把音视频转成文字 / SRT / JSON，并支持时间轴、说话人识别与分句参数，全程本地 |
| [`edgespeak-name-speakers`](edgespeak-name-speakers/SKILL.md) | `edgespeak` | 基于元数据提取、结构化证据图、可选的 EdgeSpeak 加密声纹匹配及本地回环审核页，把匿名 `speaker_N` 标签解析成有证据支持的姓名，同时保留原始 ID 并保护插播/观众片段不被误归因 |
| [`edgespeak-align`](edgespeak-align/SKILL.md) | `edgespeak` | 把音频与已有文稿、字幕文件或歌词做强制对齐 → 词级时间戳 (逐词高亮字幕、按句剪辑、配音同步)。新安装默认使用 Lattice-3、帧移 20 ms。对齐模型覆盖 346 种语言和中英混合等多语言文本，可显式启用歌词模式 |
| [`edgespeak-segment`](edgespeak-segment/SKILL.md) | `edgespeak` | 把一大段 (甚至无标点的) 文字切成自然句子，也能按新的字幕长度重切带词级时间的转录 JSON 并同步重排每个词的时间 |
| [`edgespeak-broadcast`](edgespeak-broadcast/SKILL.md) | `edgespeak-extras` | 把文字变成语音 (播报)，全程本地：官方具名音色、克隆音色或按文字描述设计的音色，支持风格指令与可复现种子，输出 WAV |
| [`edgespeak-video-voice`](edgespeak-video-voice/SKILL.md) | `edgespeak-extras` | 让代码渲染的视频 (HyperFrames、Remotion、Canvas、Manim) 在本地开口说话：生成旁白、逐字对齐，并导出驱动字幕与切镜的时间表 (JSON、`window.CUES` 脚本或帧号) |
| [`edgespeak-karaoke`](edgespeak-karaoke/SKILL.md) | `edgespeak` | 生成带样式的逐词高亮 ASS 字幕，可用真实视频帧预览预设，并尽量按源容器烧录硬字幕 |
| [`edgespeak-translate`](edgespeak-translate/SKILL.md) | `edgespeak` | 翻译带时间轴的文稿，保持时间戳与 1:1 段落映射不变——用于字幕、双语 SRT，或有长度预算的配音脚本 |

## 原理

转录、对齐、分句与播报 Skill 经 `edgespeak-cli`（`transcribe` / `align` / `segment` / `speech`）工作；视频旁白 Skill 串起 `speech` 与 `align`，再用自带的纯标准库 Python 脚本转换词级时间；卡拉 OK Skill 优先使用已配置的 EdgeSpeak MCP，CLI 作为回退。说话人命名是在 diarized JSON 上独立进行的证据推断，不会假装转录引擎已经识别出人物身份。YouTube Skill 使用 yt-dlp，在本地处理前执行用户明确授权的联网获取。翻译 Skill 完全不用 EdgeSpeak 运行时——由 Agent 自己翻译，所以文本和音频一样留在本机；它自带的校验脚本 (核对时间轴与段落映射有没有被改坏) 只需要 Node.js 18+。EdgeSpeak 的音频处理始终在设备内完成。

不经过 Skill 也能使用同样的本地能力：`edgespeak-cli mcp` 以 stdio 方式运行 EdgeSpeak MCP 服务 (提供 `edgespeak_transcribe_file`、`edgespeak_align` 等工具，见 [MCP](https://edgespeak.com/zh/docs/mcp))，它通过运行中的桌面 App 工作，不开 App 时改用 `edgespeak-cli serve` 的 HTTP `/mcp`；Python SDK (`python -m pip install edgespeak`) 封装同一套 API，例如 `EdgeSpeak().align("speech.wav", text_file="script.txt")` (见 [Python SDK](https://edgespeak.com/zh/docs/python-sdk))。

## 许可

Apache-2.0 —— 见 [LICENSE](LICENSE)。

### 显式远程 GPU 模式

对齐、转录和分句 skills 也支持按用户要求，通过公共 Python SDK 连接 HTTPS 网关或 SSH 隧道。见[远程 GPU 接入](../sdk/python/examples/remote-gpu.md)。此时音频/文本会传到用户选定的服务器；默认本地部署的隐私说明不适用于调用端。播客专用数据格式和发布编排仍由消费项目维护。
