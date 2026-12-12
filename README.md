# gempt-math
ywy's  AI-based project

GemPT 是一个本地 MCP 服务。Gemini 负责对话和验收，Codex CLI 按角色运行只读数学讨论或可写工程任务。用 SQLite 保存跨会话的任务和决策。此版本是离线测试过的原型，真实宿主和模型需自行联调。

## 0.4 原生会话预览

[安装与两轮验收](P1_1.md) · 仅适用于全局 gempt_hub。原生模式按工作区、分支、任务和角色绑定 Codex 线程。旧任务默认沿用临时模式。新增 list_sessions 和 act 的 session 参数。明确授权后可分叉本机同项目的历史会话。

## 0.3 多项目模式

已有单项目安装可直接按 [P1 全局部署与验收](P1.md) 添加 gempt_hub。让 Gemini 通过项目名找到已登记的 Git 仓库，按目录恢复任务历史。每次调用显式绑定目标项目，默认关闭 work。安装器不会批量接入其他项目，也不会导入 Codex 原生聊天。

> 请阅读 [P1.md](https://github.com/wenyaoyu921/gempt-math/blob/main/P1.md)，安装全局 gempt_hub，只登记我的既有测试项目，验证可从其他工作区读取已完成任务。不要调用真实模型。

## 0.2 版本升级

已部署的项目请让 Gemini 按 [P0 升级与验收](P0.md) 操作。新版的 work 报告需要命令与文件证据才能 accept。旧历史和决定仍可读取，旧实验需要重新补证。Git 审计来源与许可见 [第三方声明](THIRD_PARTY_NOTICES.md)。

## 让 Antigravity IDE 自动配置单项目模式

在 Gemini 中发送这句话即可开始。默认仅配置独立的 gempt-test 工作区。

> 请按 [README_AI.md](https://github.com/wenyaoyu921/gempt-math/blob/main/README_AI.md) 在本机自动部署 GemPT。执行离线测试，合并工作区配置并验证 IDE 的 history 工具。保留已有设置，不改全局配置，不发起真实模型调用。

详细步骤和回退方式见 [自动配置说明](README_AI.md)。完成自动配置后无需再做下面的手动配置。

## Windows 手动配置

需要 Python 3.11+、Git、已登录的 Codex CLI、支持 stdio MCP 的 Gemini 客户端。先在独立、可信、无敏感文件的 Git 工作副本试运行。把本工具装在工作副本以外。以下命令在本仓库根目录运行。

```powershell
python -m unittest -v
codex login status
codex exec --help
if (-not (Test-Path config.toml)) { Copy-Item config.example.toml config.toml }
notepad config.toml
```

示例使用 gpt-6.3-astra（high）和 gpt-6.2-sol（medium）。旧配置可在顶层添加 `math_effort = "high"` 和 `work_effort = "medium"`。省略强度或设为空字符串会沿用 CLI 默认行为。使用前核对账号权限以及模型支持的强度。

在 config.toml 的 math 和 work 中分别填本机可用的推理模型 ID 与执行模型 ID。空值拒绝派单。确认 CLI 支持 --ignore-user-config、--ephemeral、-m、-s 和 -o。使用默认登录方式，依赖自定义 provider 的配置需要另行适配。修改模型后重启 MCP 服务。

将下列项目合并到宿主的 MCP 配置，按实际环境替换三个路径。建议 command 使用 Python 可执行文件的绝对路径。每个项目仅启用对应的服务实例。

```json
{
  "mcpServers": {
    "gempt": {
      "command": "python",
      "args": ["D:/apps/gempt-math/gempt.py", "--config", "D:/apps/gempt-math/config.toml", "--root", "D:/work/demo"]
    }
  }
}
```

将 [GEMINI.md](GEMINI.md) 合并到宿主项目指令，保留原有规则。重启后确认能发现 history、act 和 evidence。在 Gemini 中试说「请先讨论二次方程求根的数值稳定性，等我确认范围后再写 Python 和测试」。讨论后可回复「只考虑实根，单独处理退化情形」。检查执行报告、工作区 diff 和测试记录。可选运行独立只读面板，随时查看进度。

```powershell
python panel.py --root D:/work/demo
```

## 运行边界

- history 不带参数返回最近 50 个任务的摘要，指定 task 返回完整历史。act 需要 task、version、action、note。详见 [状态与协议](ARCHITECTURE.md)。
- 配置中 daily 为项目 UTC 日调用次数，rounds 为单任务次数，timeout 单位秒，chars 为字符数。这些限制不能换算为实际账单。每条 note 最多 3000 字符，报告最多 16000 字符。
- 仅在可信目录使用。模型会读取项目材料并可能向服务商发送内容。执行角色可以修改文件。不要将凭证、私人数据、无关项目或 MCP 服务配置放进工作目录。检查宿主与 Codex 的项目级工具权限，避免递归调度。
- 本地明文状态保存在 ~/.gempt/ 下，停服后备份。按目录区分，路径相同的不同分支共享历史。用户确认由 Gemini 转述，未做独立身份验证。报告未经自动核实。
- 失败先检查 Git 差异、残留进程和 CLI 登录。超时可能留下子进程或部分修改。确认执行已停止再 recover 和 retry。面板需要 Tk，和 MCP 服务独立运行，不是内嵌式插件。
