# 来源和再分发说明

## 上游和本分支

- [MaaGF1/MaaGF1](https://github.com/MaaGF1/MaaGF1)，Copyright (c) 2025 MaaGF1。[MIT 许可全文](../LICENSE) 和 [免责声明](../docs/disclaimer.md) 随仓库保留。[原 README](../README.upstream.md) 包含上游致谢和贡献者链接。
- Copyright (c) 2026 sana1337。独立值守新增的自有代码按同一 [MIT 许可证](../LICENSE) 授权。`app/autopilot/gameboot.py` 提取自作者整合包的 watchdog.py，`runtime/speed/speedhack_safe.py` 来自该整合包的倍速控制脚本。二者由本分支作者授权以 MIT 发布。
- `app/autopilot/legacy_math.py` 改自 [上游计算动作](../agent/action/matlab.py)，保留计算语义，去除原服务注册等关联逻辑。`defaults/recipes.json` 来自整合包任务参数提取和独立版覆盖。`overrides` 收录相对公开基线需要覆盖或补充的任务图和识别模板。
- 复制或分发代码时请同时携带根目录 LICENSE 和本文件，保留原作者及贡献者的声明。第三方组件适用各自许可证。此声明不将游戏商标、图像、模型等第三方权利转授为 MIT。

## 依赖和素材

| 来源 | 本分支的使用方式 |
| --- | --- |
| [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 及 [MaaAgentBinary](https://github.com/MaaXYZ/MaaAgentBinary) | 通过 requirements 安装。遵守其开源许可及免责声明。 |
| [MaaCommonAssets](https://github.com/MaaXYZ/MaaCommonAssets) 和 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | 沿用上游资源目录，参阅 [OCR 模型说明](../assets/resource/model/ocr/README.md)。发行包保留部署所需的一套模型及 [MaaCommonAssets 许可](licenses/MaaCommonAssets.txt) 和 [PaddleOCR 许可](licenses/PaddleOCR.txt)。 |
| [Python](https://www.python.org/)、[NumPy](https://numpy.org/)、[psutil](https://github.com/giampaolo/psutil)、[pywin32](https://github.com/mhammond/pywin32)、[StrEnum](https://pypi.org/project/StrEnum/)、[xspeedhack](https://pypi.org/project/xspeedhack/) | 用户在本机安装。未在新增目录中分发解释器、第三方 wheel 或动态库。 |
| 《少女前线》 | 用于界面定位的局部模板，游戏名称、商标和美术素材归原权利人所有。项目不代表游戏开发商、运营商或 MaaGF1 上游团队。 |

如果另行制作二进制整合包，请重新核对实际包含的运行时、模型、依赖、原生组件和素材，随包提供适用的许可、版权声明及其要求的其他材料。
