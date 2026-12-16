# GemPT · Gemini 与 GPT 的本地协作工作台

GemPT 是一个本地 MCP 服务。Gemini 理解需求、独立构思、提出质疑、拆分任务、派单、核查证据并向用户汇报。GPT 通过 Codex 执行。复杂数学交由 math 推理模型讨论，用户决定方案。编程、调试、测试和实验交由 work 模型。角色对应的模型和推理强度均可配置。SQLite 保存跨会话的任务和决策。

Gemini 不直接运行命令、编辑代码、调整配置或代做实验。若 GPT 受阻，Gemini 汇报原因和缺少的证据。安装、升级和权限变更由用户或其明确授权的本机 Codex 处理。Hub 对项目派单实施权限检查，IDE 自带工具的权限仍由宿主管理。

## 0.6.6 · 补丁失败后的处理

执行模型会区分目录拒写与补丁工具单独报错。只有在规则允许且同目录可写、目标为获准的新文件、没有明确的权限或审批拒绝时，才建议模型在同一沙箱内用 Python 独占创建并回读。控制台会提示补丁失败和 Git 变化情况。已有文件冲突须单独核实。系统不自动重派，不修改权限，不保证模型一定采用建议。

history(task) 的末条记录增加 rounds_used、rounds_limit、rounds_remaining。按派发次数计数，决定与验收不占派发次数。已有历史保留。升级后重载 IDE，核对任务与当前版本再继续。控制台的目录自检不会调用模型的补丁工具。

## 0.6.5 · 在 Windows 为单个项目测试 MXC

如果根目录通过、已有子目录却报「创建文件 (13)」，请先暂停派单。错误码本身无法确定是哪条权限规则导致的。可在兼容的设备上试用 [Codex 官方 Windows MXC 沙箱](https://developers.openai.com/codex/windows/)，无需手动重置文件夹权限。

1. 等任务空闲后退出控制台，运行 GemPT-Update.cmd，完成后重载 Antigravity。
2. 在可写项目的「项目总览 → 写入自检」中逐行填写实际写入的已有子目录，选择「全部通过后启用 MXC」，开始自检。留空只检查根目录。自检不派发模型。
3. 所列各项全部成功后，当前项目绑定与分支的后续 Hub work 使用进程参数 windows.sandbox="mxc"。原生工作会话、临时工作会话均适用。保留 workspace-write 沙箱和原审批策略，不修改全局 Codex 设置、讨论模型、Windows 账户或目录 ACL。控制台显示的「跟随 Codex」表示没有 GemPT 覆盖项。project_status 的 work_sandbox_override 和 evidence 的 windows_sandbox 记录请求的覆盖项。
4. 实际支持情况取决于 Windows 组件、Codex 版本及管理策略。启用尝试失败时不保存新设置，不自动更换后端重跑。实际任务还需核查工作目录与证据。切换项目权限使旧绑定失效后请重新检查。
5. 要撤销覆盖，在同一分支重新打开「写入自检」，选择「恢复跟随 Codex，即使自检失败也恢复」，执行后核对「后续执行」。恢复只移除 GemPT 的选择，不修复原有权限问题。

## 0.6.4 · 长报告与子目录写入自检

1. 等运行中的任务结束，点「退出控制台」。运行工具目录中的 GemPT-Update.cmd，完成后重载 Antigravity。
2. 在「任务记录」点「查看完整报告」。新报告超过 4,000 字符时默认显示首尾预览，全文和证据在同一事务写入本机 SQLite。控制台显示时会遮盖疑似凭据。模型的后续上下文受 chars 限制，必要时仅缩短引用的报告。原生服务帧大小等传输限制仍然有效。
3. history(task) 返回 preview=true 时，带上该 task、report_seq 和 offset=0 再调用 history，逐页跟随 next_offset 直至 null。每页最多 6,000 字符。Hub 需带原 project 和 binding。只读分页不消耗模型额度。
4. 旧版失败记录没有保存的正文不会自动恢复。空回复会单独报错。临时 CLI 输出文件缺失或为空时，仅尝试读取本次成功完成的 JSONL 流里明确标注 final_answer 的最终消息。请核对 evidence 后再决定是否重试。
5. 「项目总览 → 写入自检」默认测试根目录，可另填最多六个已有相对目录，每行一个，例如 src 和 src/tests。逐项检查创建、读写、删除临时文件及创建和删除空目录。不接受绝对路径、上级路径、隐藏目录、链接、联接点或嵌套 Git 仓库。不会创建缺失的目标目录。若中途被强制终止，可能遗留 gempt-probe- 开头的临时项。
6. 根目录成功、子目录失败时，暂停派单并核对失败目录的权限。若全部成功，仍需在实际 work 中先验证目标目录。自检使用独立服务，不会续接任务线程，也不能证明已有文件可修改。

## 写入自检的执行方式

按照下方升级步骤更新。可写项目的「项目总览」新增「写入自检」。确认目标目录后，GemPT 用 Codex App Server 的 [command/exec](https://developers.openai.com/codex/app-server/) 在该目录按原生 work 的沙箱策略做两项固定测试。先启动一条回显命令，再用本机 Python 独占创建随机临时文件，核对内容并删除。无需开启模型会话，不改变任务、排队状态或派发计数。无法指定自定义命令。请在工作空闲时使用。

| 结果 | 后续处理 |
| --- | --- |
| 连接失败 | 核查 Codex 可用性、项目绑定及 App Server 配置。 |
| 启动沙箱命令失败 | 不重派。查看错误类别和系统错误码。通用的 setup refresh had errors 无法单独确定哪个路径出错。 |
| Python 文件读写与清理失败 | 第一步已通过。检查本机 Python 可执行权限和工作目录。异常中断可能留下 gempt-probe- 开头的 .tmp 文件。 |
| 通过 | 仅证明固定测试在这个项目中成功。请由 Gemini 核对最新任务状态与执行证据，经授权后再继续原任务。 |

检查只在本机读取当次新增的 [Windows 沙箱日志](https://developers.openai.com/codex/windows/) 片段，最多三份，每份最多 64 KiB。仅返回预设类别与错误码。并行的其它 Codex 进程也可能产生日志。不要公开原始日志、完整本机路径、访问令牌或带地址栏的截图。GemPT 不会主动重置系统权限、关闭隔离或改用更宽松的后端。

Windows 原生 work 在发送模型请求前还会自动检查一次命令启动能力。失败时保留线程和诊断证据，任务状态为 failed，不发送 turn/start。该次派发仍计入 GemPT 本机派发次数，模型用量另计。手动自检与自动检查均不能替代真实执行证据。旧版 review 记录不变。原生模式与旧版 gempt-test 专用 check_worker.py 的自检范围不同。

## 0.6.2 · 在控制台切换项目权限

1. 等待执行中的任务结束。升级前在旧页面右上角点「退出控制台」，只关浏览器标签页仍会保留旧服务。更早版本可在控制台终端按 Ctrl+C。
2. 在 Windows 运行工具目录中的 GemPT-Update.cmd。更新成功后重载 Antigravity 窗口。现有项目权限保持原样。
3. 在控制台左侧选项目，进入「项目总览」，点击「设为可写」或「恢复只读」。核对名称、编号、完整路径与当前分支后确认。
4. 告诉 Gemini 重新选择该项目并核对权限。无需重启 Hub。切换前的排队项会留在队列中并标为失效，需要先取消，再按需重新入队。

权限对该项目所有分支持续生效。可写允许执行模型修改工作区文件、运行测试和实验，仍需用户授权具体任务。切换本身不会派单，也不改变暂停状态。恢复只读不会中断正在运行的任务或撤销文件修改。其他项目不受影响。旧页面若显示冲突，刷新后重新核对。Gemini 可以按要求打开控制台，Hub 不提供改权工具。

## 0.6.1 · Windows 快速打开控制台

首次升级前等派发任务结束，关闭旧控制台的终端。按 Win + R，输入工具目录内 GemPT-Update.cmd 的完整路径并回车。更新成功后重载 Antigravity 窗口。升级会给当前 Windows 用户安装两个快捷方式，并在全局 gempt_hub 新增第 12 个工具 open_console。

| 入口 | 用法 |
| --- | --- |
| Antigravity | 对 Gemini 说「打开 GemPT 控制台」。仅请求在本机默认浏览器打开，无需选择项目或调用 GPT。 |
| 开始菜单 | 按 Win，搜索 GemPT，打开「GemPT 控制台」。 |
| 桌面 | 双击绿色立方体图标「GemPT 控制台」。 |

同一 Windows 登录会话、同一安装目录的多次启动共用一个本机服务，浏览器可能新增标签页。访问地址和密钥不会写入快捷方式或回传给 Gemini。关闭网页后控制台仍在后台运行。点右上角「退出控制台」可停止服务，不会停止 Hub 或模型任务。下次升级前先退出旧控制台。

快捷方式只属于当前用户，不需要管理员权限，不注册开机启动。安装会保留同名的非托管快捷方式。若系统限制快捷方式创建，仍可从 Antigravity 打开或运行 GemPT-Console.cmd。在工具仓库执行 `python desktop.py install` 可单独修复快捷方式，`python desktop.py remove` 可移除本安装创建的两个快捷方式。再次运行安装器会重新创建。非 Windows 环境沿用 `python console.py`。

## 0.6 预览版 · 对话接入

**[更新、对话示例与集中验收](P1_3.md)** · 已安装 0.5 时双击 GemPT-Update.cmd，成功后重载 Antigravity。用自然语言扫描候选，批量接入已有 Git 仓库，或新建本地项目。Hub 新增第 11 个工具 onboard_projects。每批在本机核对一次，默认只读。日常接入无需打开网页或终端。

## 0.5 集中预览版

**[Windows 升级、控制台与集中验收](P1_2.md)** · 全局 Hub 提供十个工具。新增本地网页控制台、可确认的项目记忆、按项目切换角色模型、手动串行队列和用量统计。控制台只监听本机。无需额外 Python 包，旧的只读桌面面板仍可使用。

- 已在预览分支的用户，先确认工作树干净并快进到本版，再运行 `python launch.py --install --project lab --open`。lab 代表已登记的测试项目 ID。该步骤不启动真实模型。之后刷新 IDE。
- 已经装好本版的用户，平时双击 `GemPT-Console.cmd`。下次更新可用 `GemPT-Update.cmd`。新装按集中验收说明完成项目登记。
- 方案讨论与原生续接可合为两轮实测。默认不自动执行。运行中的进程不会被暂停按钮中断，队列也不会自动消耗额度。

## 0.4.1 方案讨论预览

> 在实验项目里和 GPT 商量一下稀疏矩阵的求解路线。你先给出独立想法，比较不同方案各自最容易失败的条件。只讨论，别写代码。

Gemini 可以直接回答简单问题。需要第二视角时，通过 `act(action="discuss")` 征询 GPT。独立构思时先给约束，不先给结论。定向审稿时可以给出原方案。用相同指标比较，明确双方分歧及可能改变推荐的证据。具体证明用 `math`，写代码和实验用 `work`。进入讨论后，只有用户明确选择才记录 `decide`，还需执行授权和可写项目才能动手。

全局安装器随规则安装 [gempt-deliberate](skills/gempt-deliberate/SKILL.md)。默认一次征询，有实质分歧时可再问一次。这是协作约定，实际调用仍受 `daily` 和 `rounds` 限制。只核查或要求 Gemini 自己想时不派单。

旧配置可直接使用，`discuss` 默认沿用 `math` 的模型和推理强度。要独立选择，可在 config.toml 设置 `discuss` 和 `discuss_effort`。单独指定讨论模型但省略强度时采用 CLI 默认强度。显式配置的模型失败时不自动改用其他模型。原生模式按角色隔离线程，任务历史与用户决定仍可在同一任务内共享。

## 0.4 原生会话预览

[安装与两轮验收](P1_1.md) · 仅适用于全局 gempt_hub。原生模式按工作区、分支、任务和角色绑定 Codex 线程。旧任务默认沿用临时模式。新增 list_sessions 和 act 的 session 参数。明确授权后可分叉本机同项目的历史会话。

## 0.3 多项目模式

已有单项目安装可直接按 [P1 全局部署与验收](P1.md) 添加 gempt_hub。让 Gemini 通过项目名找到已登记的 Git 仓库，按目录恢复任务历史。每次调用显式绑定目标项目，默认关闭 work。安装器不会批量接入其他项目，也不会导入 Codex 原生聊天。

使用稳定版时由本机 Codex 按 [P1.md](P1.md) 安装。预览版请按 [P1_1.md](P1_1.md) 升级。刷新服务后再让 Gemini 核查项目和旧任务。

## 0.2 版本升级

旧单项目升级由本机 Codex 按 [P0 升级与验收](P0.md) 操作。新版的 work 报告需要命令与文件证据才能 accept。旧历史和决定仍可读取，旧实验需要重新补证。Git 审计来源与许可见 [第三方声明](THIRD_PARTY_NOTICES.md)。

## 让本机 Codex 配置单项目模式

在工具仓库的本机 Codex 中发送以下指令。默认仅配置独立的 gempt-test 工作区。

> 请按仓库中的 README_AI.md 在本机部署 GemPT。执行离线测试，合并工作区配置并验证本机 MCP 子进程。保留已有设置，不改全局配置，不发起额外模型调用。报告结果后停止，IDE 内的 history 由 Gemini 核查。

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
- 配置中 daily 为项目 UTC 日调用次数，rounds 为单任务次数，timeout 单位秒，chars 为字符数。这些限制不能换算为实际账单。每条请求 note 最多 3000 字符，报告全文单独保存，不受旧版 16000 字符上限约束。
- 仅在可信目录使用。模型会读取项目材料并可能向服务商发送内容。执行角色可以修改文件。不要将凭证、私人数据、无关项目或 MCP 服务配置放进工作目录。检查宿主与 Codex 的项目级工具权限，避免递归调度。
- 本地明文状态保存在 ~/.gempt/ 下，停服后备份。按目录区分，路径相同的不同分支共享历史。用户确认由 Gemini 转述，未做独立身份验证。报告未经自动核实。
- 失败先检查 Git 差异、残留进程和 CLI 登录。超时可能留下子进程或部分修改。确认执行已停止再 recover 和 retry。面板需要 Tk，和 MCP 服务独立运行，不是内嵌式插件。
