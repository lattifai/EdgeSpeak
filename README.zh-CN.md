# EdgeSpeak

[English](README.md) · **简体中文**

面向 Claude Code 的本机语音工作流。EdgeSpeak 通过本机的 `edgespeak-cli` 在你自己的电脑上转录、对齐音视频。EdgeSpeak 不会上传你的录音；只有你自己部署了远程网关服务器、并让 Claude 使用它时，音频才会发到那台服务器。

## 能做什么

| Skill | 能力 |
|-------|------|
| `edgespeak-transcribe` | 把音视频转成文字、SRT 或 JSON，支持词级时间、匿名说话人标签和字幕分句参数 |
| `edgespeak-align` | 把音频与已有文稿做强制对齐，得到词级时间戳 |
| `edgespeak-segment` | 把长段或无标点的文字切成自然句子，也能重切带词级时间的转录 |

请求合适时 Claude 会自动使用这些 Skill，也可以直接调用，例如 `/edgespeak:edgespeak-transcribe`。

## 前置要求

- **本机的 EdgeSpeak CLI。** 按 [edgespeak.com/docs/cli](https://edgespeak.com/docs/cli#install) 的步骤安装，支持 macOS Apple Silicon、Linux x86_64 和 Windows x64 (EdgeSpeak 桌面 App 也自带它)。
- **同一台电脑上的 Claude Code。** 这些 Skill 调用的是你电脑上的 CLI，所以不能在 claude.ai 对话的云端沙箱里运行。从 Claude 官方目录添加插件后，请在 Claude Code 里使用。
- **EdgeSpeak 账户激活。** 运行 `edgespeak-cli login`，登录官网并批准本机，同步 Free、订阅或历史买断方案。Free 无需先购买。方案见 [edgespeak.com](https://edgespeak.com)。

## 数据与联网

- EdgeSpeak 在你的电脑上转录音频和视频，这些 Skill 不会上传它们。你让 Claude 处理的转录文字会成为 Claude 对话的一部分。
- 如果你明确要求使用自己部署的远程 EdgeSpeak 网关，转录、对齐和分句这三个 Skill 会把音频或文字发送到那台服务器，不会发往别处。它们不会自行切换到远程服务器。
- `edgespeak-cli` 在激活或刷新授权时会连接 edgespeak.com；首次使用时会从 download.edgespeak.com 以及 EdgeSpeak 在 huggingface.co、modelscope.cn 上的模型仓库下载模型文件。

隐私政策：[edgespeak.com/privacy](https://edgespeak.com/privacy)

## 更多 EdgeSpeak Skill

卡拉 OK 字幕、带时间轴的翻译、按证据命名说话人等 Skill 附带辅助脚本，因此发布在面向 Claude Code 的 EdgeSpeak 插件市场：

```
/plugin marketplace add lattifai/EdgeSpeak
/plugin install edgespeak@edgespeak
/plugin install edgespeak-extras@edgespeak
```

市场里的 `edgespeak` 插件也包含上面这三个 Skill，装了它就请移除这个官方目录插件，避免加载两遍。

## 支持

问题反馈：[github.com/lattifai/EdgeSpeak/issues](https://github.com/lattifai/EdgeSpeak/issues)

## 许可

Apache-2.0，见 [LICENSE](LICENSE)。
