# 独立值守使用说明

本目录适用于 Windows x64 和国服 PC 客户端。识别坐标按 1280 × 720 设计。保留原客户端和资源目录结构，运行前关闭其他会控制同一游戏窗口的脚本。见 [项目来源与风险](../README.md)。

## Windows 发行包

从 [Releases](https://github.com/sana1337/MaaGF1-Reforged/releases/latest) 选择 `windows-x64.zip` 附件，解压到固定位置。使用带 Tk 和 pip 的 Python 3.14 x64，双击 `0-首次安装.cmd`。它在当前目录创建虚拟环境，联网安装固定版本依赖，初始化尚不存在的用户配置。首次安装不会登录游戏、启动任务或注册计划任务。

发行包已合并资源，不需要运行 `prepare.py`。首次安装后直接阅读[首次运行前](#首次运行前)。更新时先停脚本，在新目录解压并重新安装。按需迁移自己的配置和进度，避免覆盖现有配置，也不要跨目录复制虚拟环境。跨账户运行需让两个账户均可使用同一基础 Python，建议安装到所有用户可访问的位置。

## 从源码准备

使用带 Tk 的 64 位 Python 3.14。请取得完整 Fork，单独下载本目录会缺少上游资源。确认 `python --version` 显示 3.14 后，在仓库根目录的 PowerShell 中执行以下命令。

```powershell
Set-Location independent
python -m venv runtime/python
.\runtime\python\Scripts\python.exe -m pip install -r requirements.txt
.\runtime\python\Scripts\python.exe -X utf8 prepare.py
.\runtime\python\Scripts\python.exe -B -E -s -X utf8 tools/run_checks.py
```

`prepare.py` 把上游 `assets/resource` 和本目录 `overrides` 组合到 `resources`，按 `defaults` 初始化缺少的配置。已有资源目录时会拒绝覆盖。更新前停止脚本，备份配置和进度，将旧 `resources` 改名后重建。配置已有的字段不会自动升级，请与新默认值比较。不可将他人的状态目录复制到自己的实例。

## 首次运行前

1. `config/game.ini` 与 `runtime/speed/speedog.conf` 的游戏版本保持一致，默认 Epic。使用 Steam 时两处都选 steam。核对游戏安装位置和进程名。倍速组件依赖 xspeedhack，可能影响游戏稳定性和账号安全。
2. 默认由当前 Windows 用户同时运行游戏和状态窗。分用户部署时，修改 `config/session.json` 的 game_user、dashboard_user 和 `config/dashboard.json` 的 user，确保双方已交互登录且对所需目录有权限。跨会话启动可能注册 Windows 计划任务，先核对 `app/*.ps1` 和运行权限。
3. `config/settings.json` 的 routine 控制各自动事项，随附配置默认启用。订单每周计划夜战装备、状态弹各 10，独立单次菜单内可以更改。周常可能花费采购币，收归仅适用于已配置的目标池。先核对池名、梯队、资源与游戏界面，按需关闭不使用的事项。5-4E 使用第 4 队作主队，第 1 队辅助。后勤固定使用 11–14 队。
4. 默认沿用已有登录态。若需要补密码，只在本机按需配置登录文件，注意文件以明文保存。不要把凭据、状态、截图或日志上传到仓库或 Issue。只使用可信来源的管线与配置，计算节点可以执行表达式。

## 主用户状态窗

- **手动打开**。在配置的主用户桌面双击 `3-查看状态.cmd`，直接启动只读窗口。它会校验当前 Windows 用户是否与 `config/dashboard.json` 的 `user` 一致。该入口不启动游戏，也不会将窗口切换到另一个桌面。
- **自动打开**。运行任务时执行器写入 `state/overlay-open.json`。主用户的 `overlay-watch` 进程每秒查看请求，调用 `overlay` 显示窗口。锁文件防止重复开窗。关闭状态窗不会关闭执行器。需要时可以手动重开。
- **分账户配置**。例如游戏用户为 GFL，主用户为 Administrator，填写下列两个文件。若只是单用户运行，保留安装生成的配置即可。

`config/session.json`

```json
{"game_user":"GFL","dashboard_user":"Administrator"}
```

`config/dashboard.json`

```json
{"user":"Administrator"}
```

首次跨账户启动建议从主用户发起，确保有权限注册交互式计划任务。主用户登录时，`GFL-Independent-<目录标识>-Dashboard` 任务运行窗口宿主。注册失败先检查 `state/dashboard-host-status.json`、两个文件的主用户设置和目录权限。仅把读写权限授予需要运行项目的可信账户。变更安装路径后，计划任务所用的目录标识也会变化。

窗口从 `state/state.json` 读取日程与核对时间，借助 `state/speed.json` 的进程号、进程名与创建时间核实游戏会话，通过系统进程信息读取句柄数。底栏阈值来自 `config/settings.json` 的 `guard.handle_soft`。未能核实当前游戏进程时先检查该账户的进程查询权限。倒计时显示“待确认”时，等本轮任务采集结果，不要清空进度文件。

## 操作入口

| 文件 | 用途 |
| --- | --- |
| `1-单次任务.cmd` | 单独执行收归、宿舍、兵棋或人形拆解，亦可打开特殊订单设置。 |
| `2-1-灰域探查.cmd`、`2-2-13-4.cmd`、`2-3-0元购.cmd` | 选择其中一个长任务。登录自启需要自行设置对应计划任务。 |
| `3-查看状态.cmd` | 查看日常、后勤、营地、脉冲、周常、兵棋、倍速与句柄。游戏重开后重新核实易变项。 |
| `4-结算后暂停.cmd`、`5-立即停止.cmd` | 请求在安全点退出或立即停止脚本输入。 |

源码另有 6–8 号开发入口，对应离线检查、本地诊断和单独验证登录。Windows 发行包不含这些入口及开发命令模块。正常任务启动时仍会处理登录。

**临时接管**时在游戏用户的控制窗中点“暂停接管”。可以点“继续运行”或选择另一个长任务。切换先释放旧流程，已有战局可能需要等待结算。有原长任务时，连续五分钟无键鼠活动会尝试恢复。想长期停用请点“停止脚本”。

**单次拆解不可逆。** 二星用智能选择，三星、四星分别逐张选择。核对预览和高星确认，无法确认就停止。此范围仅适用于手动单次入口，长任务满仓仍使用原刷图管线。运行中点“结束单次”保留控制窗口，已提交到游戏的操作不能撤回。

## 排障

按 `state/job.json` 的 ID 查找 `state/logs` 和 `state/diagnostics`。核对 `owner.json` 心跳及最后节点，再查看 `paused.json` 和 `worker-recovery.json`。派发失败时查看 `dispatch-retry.json` 的错误类型与下次重试时间。记录可能来自上次运行，须核对任务 ID 和时间。

- 灰域、13-4、0 元购各自记录过去一小时的故障，等待间隔依次为 0、0、30、60、120、240、300 秒，此后保持 300 秒。冷却期间日志窗口继续等待。自动日程异常可延后一小时核对，手动单次不自动重放。
- 看护等待新执行器确认接收，派发失败先等 15 秒再按恢复策略重试。执行器每 5 秒检查自己的看护进程。两者同时被结束、系统注销或机器关机后，需要重新启动入口。
- 登录结果不明、采购扣费方式不符、部分战局无法确认时，保留游戏现场，不自动提交。人工处理后回主菜单，脚本在原进程和窗口上连续两次确认后恢复。点击停止可取消接管。最小化、窗口身份变化、并发控制等保护仍可能需要手动重新启动。
- 不要通过清空状态文件绕过采购、订单或身份复核。


## 构建发行包

在仓库根目录用 `python independent/tools/build_release.py MaaGF1-Reforged-windows-x64.zip` 从 HEAD 创建新文件。可用 `--revision` 指定提交。构建脚本读取 Git 中的文件清单，合并识别资源，只打包运行入口、配置默认值、两种窗口、脚本、安装工具及许可。输出文件已存在时拒绝覆盖。
