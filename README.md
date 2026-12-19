# RIGOL DG4062 信号发生器控制

通过 USB 在 Windows 上控制 **RIGOL DG4062** 的 CH1、CH2。程序核验 DG4062 的型号，支持读回两路波形、频率、幅度、直流偏置、设定负载和输出状态。

**[下载 Windows x64 便携包](https://github.com/yancheng-wen/rigol-dg4062-control/releases/latest/download/DG4062Control-Windows-x64.zip)** · [版本与校验值](https://github.com/yancheng-wen/rigol-dg4062-control/releases) · [博客介绍](https://yancheng-wen.github.io/projects/rigol-dg4062-control.html)

解压完整 ZIP，双击其中的 **DG4062Control.exe**。便携包自带 Python 和 Qt 运行组件，连接仪器还需要另行安装系统兼容的 **64 位 NI-VISA**，并安装 USB 仪器支持。

![DG4062 信号发生器控制完整界面，使用演示参数](docs/interface.png)

## 连接与使用

1. 用 USB 数据线把电脑接到 DG4062 后面板的 **USB DEVICE** 口。在仪器上选择 **Utility → I/O Config → USB Dev → PC**。
2. 安装 [NI-VISA](https://www.ni.com/en/support/downloads/drivers/download.ni-visa.html)，核对操作系统、64 位应用支持和 USB 驱动。必要时重启或重新插拔 USB 线，再检查设备是否出现在 NI MAX 的 USB 仪器列表中。
3. 打开软件后会查找设备，也可点击 **查找 USB**。只有一台匹配设备时会自动连接并读回状态。找到多台时，选择对应的 USB VISA 资源，再点击 **连接**。
4. 选择一种波形并按需修改频率、幅度或偏置，再点该通道的 **应用参数**。支持正弦、方波、斜波、脉冲、噪声和直流。不同波形的可设字段会随界面变化。
5. 用各通道的 **开启输出** 或 **关闭输出** 单独控制输出。**读取实机** 可同步从仪器面板修改后的设置。幅度单位和设定负载以读回值为准，幅度单位需在仪器面板切换。

连接和读取走查询流程。参数写入和输出开关由不同的按钮提交，并分别核对返回状态。如果设备管理器显示代码 28，先检查 NI-VISA 的 USB 仪器驱动。仪器菜单参见 [RIGOL DG4000 用户指南](https://www.rigol.com/dam/global/downloads/brochures/en/user-manual/waveform-generators/DG4000_UserGuide_EN.pdf#page=184)。

## 工作流程

![DG4062 的 USB VISA 枚举、身份校验、参数写入和输出读回流程](docs/flow.svg)

[English diagram (SVG)](docs/flow-en.svg)

图形窗口把 VISA 操作交给后台线程。驱动枚举 USB 仪器资源，用 SCPI 核验设备身份，再读取两路状态。写入时只提交指定通道的参数，读回后将实机状态同步给界面。输出开关走同一个会话下的独立操作。

## 从源码运行

使用 Windows x64 的 Python 3.11 环境安装依赖并启动应用。

~~~powershell
python -m pip install -r requirements.txt
python dg4062_app.py
~~~

## 命令行与脚本

CLI 使用相同的 VISA 驱动，输出 JSON。可先执行只读命令核对 USB 地址和仪器当前状态。

~~~powershell
python dg4062_cli.py --help
python dg4062_cli.py scan
python dg4062_cli.py status
~~~

存在多台设备时，将 **scan** 返回的资源字符串作为 **--resource** 的值，放在操作名之前。Python 可导入 **rigol_usb.connect_generator**，在一个会话里读取两路状态、设置指定通道并检查输出读回。可把输出接到示波器，并用 [SIGLENT 示波器工作台](https://github.com/yancheng-wen/siglent-scope-workbench) 读取波形完成联调。

## 构建与许可

~~~powershell
python -m pip install -r requirements-build.txt
.\build.ps1
~~~

应用源码采用 [GPL-3.0](LICENSE)。构建入口、第三方组件、许可及相应源码说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。
