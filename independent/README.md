# 独立值守使用说明

本目录适用于 Windows x64 和国服 PC 客户端。识别坐标按 1280 × 720 设计。保留原客户端和资源目录结构，运行前关闭其他会控制同一游戏窗口的脚本。见 [项目来源与风险](../README.md)。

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

## 操作入口

| 文件 | 用途 |
| --- | --- |
| `1-单次任务.cmd` | 单独执行收归、宿舍、兵棋或人形拆解，亦可打开特殊订单设置。 |
| `2-1-灰域探查.cmd`、`2-2-13-4.cmd`、`2-3-0元购.cmd` | 选择其中一个长任务。登录自启需要自行设置对应计划任务。 |
| `3-查看状态.cmd` | 查看日常、后勤、营地、脉冲、周常、兵棋、倍速与句柄。游戏重开后重新核实易变项。 |
| `4-结算后暂停.cmd`、`5-立即停止.cmd` | 请求在安全点退出或立即停止脚本输入。 |
| `6-离线检查.cmd` | 检查配置与资源。完整测试命令见上文。 |
| `7-打开日志与故障现场.cmd`、`8-仅验证登录.cmd` | 分别用于本地排障、实机登录验证。 |

**临时接管**时在游戏用户的控制窗中点“暂停接管”。可以点“继续运行”或选择另一个长任务。切换先释放旧流程，已有战局可能需要等待结算。有原长任务时，连续五分钟无键鼠活动会尝试恢复。想长期停用请点“停止脚本”。

**单次拆解不可逆。** 二星用智能选择，三星、四星分别逐张选择。核对预览和高星确认，无法确认就停止。此范围仅适用于手动单次入口，长任务满仓仍使用原刷图管线。运行中点“结束单次”保留控制窗口，已提交到游戏的操作不能撤回。

## 排障

按 `state/job.json` 的 ID 查找 `state/logs` 和 `state/diagnostics`。核对 `owner.json` 心跳及最后节点，再查看 `paused.json` 和 `worker-recovery.json`。保活有重试上限，不保证所有页面自动恢复。不要通过清空状态文件绕过采购、订单或身份复核。
