# EdgeSpeak

[English](README.md) · **简体中文**

面向桌面端、CLI、MCP 与 AI Agent 工作流的隐私优先端侧转录、对齐、分句和语音工具。

[版本发布](https://github.com/lattifai/EdgeSpeak/releases) ·
[官方网站](https://edgespeak.com) ·
[更新记录](https://edgespeak.com/zh/changelog) ·
[Agent Skills](skills/README.zh-CN.md)

## 桌面端下载

| 平台 | 状态 |
| --- | --- |
| Apple 芯片 Mac | Stable |
| Windows 10/11 x86_64 | 未签名 Preview |

桌面安装包与校验值请从
[GitHub Releases](https://github.com/lattifai/EdgeSpeak/releases) 下载。

## 安装 CLI

Apple 芯片 Mac 或 x86_64 Linux：

```bash
curl -fsSL https://edgespeak.com/install.sh | sh
```

Windows 10/11 x86_64：

```powershell
irm https://edgespeak.com/install.ps1 | iex
```

Windows 默认使用 CPU 或 Vulkan。如需启用 CUDA：

```powershell
$env:EDGESPEAK_WINDOWS_ACCELERATOR = "cuda"
irm https://edgespeak.com/install.ps1 | iex
```

登录官网并批准本机，同步账户的 Free、订阅或历史买断方案。Free 无需先购买。然后确认运行时状态：

```bash
edgespeak-cli login # 或：edgespeak-cli activate <KEY>
edgespeak-cli status
```

## CLI 与 MCP

```bash
edgespeak-cli transcribe meeting.m4a -o meeting.json
edgespeak-cli align meeting.m4a --text-file transcript.txt -o aligned.json
edgespeak-cli segment --file transcript.txt -o sentences.json
claude mcp add edgespeak -- edgespeak-cli mcp
```

MCP 服务会把调用转给本地网关，使用时请保持 EdgeSpeak 桌面 App 打开。不用 App 时
（例如在 Linux 上），先在另一个终端运行 `edgespeak-cli serve`，再带上它的地址注册：

```bash
claude mcp add edgespeak --env EDGESPEAK_BASE_URL=http://127.0.0.1:1118/v1 -- edgespeak-cli mcp
```

其他客户端的设置、检查方法和排错见 [llms-install.md](llms-install.md)（英文），
完整的工具参数见 [MCP 文档](https://edgespeak.com/zh/docs/mcp)。

新安装默认使用 Lattice-3 对齐，帧移为 20 ms。升级保留已有的模型选择。对齐歌词时，请按演唱顺序写入每次重复的歌词；没有段落标题时可以加 `--lyric-input`。

## Agent Skills

当前 Agent Skill 清单与安装方式请查看
[EdgeSpeak Skills](skills/README.zh-CN.md)。Claude Code 用户也可以以插件方式安装：
`edgespeak` 负责转录、对齐与字幕，`edgespeak-extras` 负责语音播报、视频旁白与 YouTube 获取。

```
/plugin marketplace add lattifai/EdgeSpeak
/plugin install edgespeak@edgespeak
/plugin install edgespeak-extras@edgespeak
```

Codex 读取同一个插件市场；Antigravity 和 Gemini CLI 把全部九个 Skill 作为一个插件或扩展安装：

```bash
# Codex
codex plugin marketplace add lattifai/EdgeSpeak
codex plugin add edgespeak@edgespeak
codex plugin add edgespeak-extras@edgespeak

# Antigravity
agy plugin install https://github.com/lattifai/EdgeSpeak

# Gemini CLI
gemini extensions install https://github.com/lattifai/EdgeSpeak --ref main
```

## 仓库

本仓库包含公开文档、Agent Skills 和 GitHub Releases；产品源码与构建产物在其他仓库维护。

[发布清单](docs/RELEASING.zh-CN.md) ·
[问题反馈](https://github.com/lattifai/EdgeSpeak/issues)
