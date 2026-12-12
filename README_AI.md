# 让本机 Codex 配置 GemPT

适用环境为 Windows、Antigravity IDE、Python 3.11+、Git 以及已登录的 Codex CLI。安装到独立测试工作区。前两节的本地操作由用户或用户授权的本机 Codex 执行。Gemini 负责沟通、独立构思、交叉质疑、派单和核查，无需执行命令或修改 JSON。

## 1　定位工程并检查环境

本次授权范围为本地部署、备份、离线测试和读取测试工作区的工具状态。保持现有代理、TUN、证书校验、登录方式和审批策略。不要安装根证书、修改系统或全局 MCP 配置、上传文件、查看凭证或发起真实模型任务。若 IDE 请求文件或终端授权，向用户说明所需目录和用途。

默认工程在 E:\AI\gempt-math，测试目录在 E:\AI\gempt-test。若用户指定其他路径，使用其路径并保持两目录互为兄弟目录。不要用真实项目做首次安装。打开的目录已是本仓库时优先使用该目录。

在 PowerShell 中执行。每一步检查退出码，失败先解决原因，不要强制覆盖用户修改。

```powershell
$App = 'E:\AI\gempt-math'
$Demo = Join-Path (Split-Path -Parent $App) 'gempt-test'
if (-not (Test-Path -LiteralPath $App)) {
    New-Item -ItemType Directory -Force (Split-Path -Parent $App) | Out-Null
    git clone https://github.com/wenyaoyu921/gempt-math.git $App
    if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
}
Set-Location -LiteralPath $App -ErrorAction Stop
git status --short
git branch --show-current
```

已有仓库先在本机核对 origin 指向 wenyaoyu921/gempt-math，禁止打印含令牌的 URL。确认是 main 且工作区干净后运行 `git pull --ff-only origin main`。目录冲突或分支不符时保留原目录，向用户说明。不要 reset、clean、stash 或切换分支。

```powershell
python --version
git --version
codex --version
codex login status
codex exec --help
```

确认 Python ≥ 3.11、Codex 已登录、支持 --ignore-user-config、--ephemeral、--json、-m、-c、-s 和 -o。若 Python 有多个版本，后续统一使用同一个可用解释器。不要读取 auth.json。确认 gempt-test 为新目录、空目录或此前创建的专用测试仓库，若包含无关项目则停止。核对 setup_antigravity.py 的写入范围。

## 2　执行自动配置

```powershell
python -m unittest -q
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
python setup_antigravity.py --root $Demo
if ($LASTEXITCODE -ne 0) { throw 'Setup failed' }
```

脚本自动创建测试 Git 仓库、生成本机绝对路径，使用实际服务进程完成 initialize、tools/list 和 history。通过后合并项目 GEMINI.md、.gitignore 和 .agents/mcp_config.json。其他 MCP 服务保留，不要把原文件内容、备份或历史正文发到聊天。

- 新配置和识别出的原版空白模板采用 math = gpt-6.3-astra、math_effort = high、work = gpt-6.2-sol、work_effort = medium。保留已有有效自定义配置。若提示 CLI default，报告未显式指定的角色，不要擅自替用户切换模型。
- 脚本会在修改已有文件前生成同目录 .gempt-时间戳.bak。重复运行相同配置不会叠加规则。已有同名异配置、含注释的 JSON 或重复键会停止，不要清空文件。如需回退，先停止服务器，对照本次 Updated 和 Backup 记录逐个恢复，保留后续修改。新建的 MCP 配置只移除本次的 gempt 条目。不要删除工作区、其他服务或记忆库。
- 本地配置使用 [Antigravity IDE 的工作区 MCP 文件](https://antigravity.google/docs/mcp/)。仅用于可信的本机测试目录，勿把绝对路径、备份和凭证提交到 Git。对工作区中任何 MCP 启动命令的变更都先审查再加载。

## 3　由 Gemini 核查 IDE 实际连接

看到 Local MCP OK 只代表子进程自检通过。用 Antigravity IDE 将 gempt-test 作为工作区根目录打开。保存当前会话内容，避免强制关窗。若当前代理无法切换窗口，只让用户打开该目录并在新会话发送下方指令。

> 请阅读当前目录 GEMINI.md，仅调用 gempt 的 history，不派发任务。报告工具是否成功以及任务数量，不输出历史正文。

从 IDE 的 MCP Servers 管理页刷新服务或重新加载工作区，确认可发现 history、act 和 evidence，且 gempt 服务指向本测试目录。若有同名全局服务或定位不明，停止并报告。通过 IDE 实际调用一次 history，空数组也是成功。工具暂不可见时报告“本机自检通过，IDE 待连接”，不要用终端模拟成功。检查是否打开了正确的根目录、IDE 是否支持工作区配置、工作区信任提示和重启后的 PATH。

## 4　汇报与后续验收

只汇报版本、测试结果、配置文件路径、备份路径、模型与强度、MCP 自检、IDE 工具调用结果及剩余阻塞。区分已验证和未验证。配置任务到此结束。

用户之后可以另发以下真实测试，届时会消耗 Codex 额度。

> 用 gempt 的 math 讨论二次方程求根的消去误差，先讲清楚反例和可选方案，等我拍板。确认后再用同一任务的 work 写 Python 和测试。

执行前检查用户决定，执行后核对 diff 和测试输出。新开会话用 history 找回原决策，验证跨会话记忆。
