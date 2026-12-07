# WinKit · v0.2.0

> **统一开发与 CI/CD 约定：** 所有活跃工程均采用 `main` 作为唯一日常开发分支。ChatGPT、Codex 及其他开发者直接在 `main` 修改、提交和推送，无需创建功能分支或 PR、无需额外合并环节，以便快速触发已配置的 CI/CD（持续集成与持续交付）。具体触发范围以各仓库现有工作流为准；保留必要的构建、签名、完整性验证及独立自动化测试。除非仓库所有者明确要求，否则不得改变此开发方式。

个人 Windows 桌面小工具集合。绿色免安装、本地优先、统一管理。支持联网安装可选 pip 依赖，无需管理员权限（仍须遵守设备安全策略）。

## 快速开始

1. 使用 Windows 10/11、Python 3.9+（含 tkinter 和 pip）。建议 Python 3.11/3.12 x64。
2. [下载完整仓库 ZIP](https://github.com/z2846852/winkit/archive/refs/heads/main.zip)，解压到可写目录，双击根目录的 [WinKit.pyw](https://github.com/z2846852/winkit/blob/main/WinKit.pyw)。私有仓库须登录有权限的 GitHub 账户。
3. 也可使用已认证的 Git：`git clone https://github.com/z2846852/winkit.git`，以后在管理器中检查和应用快进更新。
4. 默认不需要额外依赖。需要 WinKit 托盘或 NoiseWatch 时，在总览点击“安装可选依赖”，安装后重启。依赖安装到本地 .winkit/deps（pystray、Pillow、numpy、sounddevice），不修改全局 Python 安装。
5. 如双击没有反应，在 PowerShell 中运行 `python WinKit.pyw` 查看错误。

## 当前工具与旧工具

| 工具 | 功能 |
| --- | --- |
| [EyeBreak v2.2](EyeBreak/EyeBreak.pyw) | 静音护眼计时、呼吸渐变边框；提醒出现即可以关闭本次，不需等待 |
| DevClip | 64 位整数 / 位解析、JSON、Windows/WSL 路径、UTF-8 C 字节数组 |
| NetWatch | 代理端口、DNS、TCP、直连及代理 HTTPS 测试；可选每分钟监控 |
| TimeTrace | 日/周/月趋势、上期对照、应用排行与环比、带时间戳的使用片段、JSON 导出 |
| 文本整理 | 去空行、去重、排序、清理首尾空格 |
| 文件校验 | SHA-256 计算及双文件内容比较，只读 |
| 目录体积 | 一级目录和文件逻辑大小排行，只读 |
| DevMonitor | 复用 Windows SSH 配置，读取 Ubuntu uptime、内存、磁盘和进程；可选每分钟监控 |
| GitDoctor | Git 对象、异常 tmp_obj_*、worktree、工作区只读扫描 |
| EnglishBar | 本地句库、TXT 导入、桌面置顶句子 |
| NoiseWatch | 麦克风相对电平 dBFS 与实时频谱；不录音、不上传 |

旧版 DevClip、NetWatch、DevMonitor、GitDoctor、EnglishBar、NoiseWatch 默认隐藏，可在总览勾选“显示旧工具”恢复；不删除原功能或数据。

## 使用和隐私

- 管理器内的监控和麦克风默认关闭，手动启动。TimeTrace 保存进程文件名、日期、近似使用时长及 v0.2.0 起的使用片段起止时间；不记录窗口标题、键盘或截图。
- NoiseWatch 仅在明确启动后采样，未校准麦克风不能测准确 dB SPL。
- DevMonitor 需要系统 ssh、已验证的主机密钥和免交互认证；GitDoctor 需要系统 Git。GitDoctor 不自动删除任何内容。
- 管理器的 .winkit 目录保存本地数据、依赖和日志，EyeBreak 保留自身 JSON 配置。
- 私有仓库更新仅支持已认证的 Git 工作副本；ZIP 下载版本可手动下载新版覆盖程序文件，不覆盖本地配置。管理器只允许 main 干净工作区的快进更新，不保存令牌。更新后重启。
- EyeBreak 仍独立运行，使用原有托盘退出。管理器退出不会强制终止 EyeBreak。
- v0.2.0 保留旧 usage 日汇总表，新增 usage_segments 记录时间轴。旧日汇总无法恢复小时级时间戳。日/周/月可查看上期对照；未结束周期显示进度对照而非严格环比，空数据不代表零使用。时间轴页面最近300段，导出支持所选周期全部片段。
- v0.2.0 与 EyeBreak v2.2 的新功能尚未在真实 Windows 桌面实测。当前未实现全局快捷键、开机自启、统一光晕通知或自动同步个人 GitHub 数据。

## EyeBreak 独立使用

[下载 EyeBreak.pyw](https://github.com/z2846852/winkit/raw/refs/heads/main/EyeBreak/EyeBreak.pyw)，双击即可运行（Python 3.8+，无需额外依赖）。默认远眺 20 分钟/20 秒、眨眼闭目 30 分钟/15 秒、起身 60 分钟/120 秒，均可调整；周期并非医学硬性标准。隐藏后双击托盘恢复。v2.1 修复托盘恢复崩溃，用户已验证可用；v2.2 新增即时关闭本次提醒。

## 维护约定

- 独立工具保留稳定入口；管理器内功能先以单文件集成，后续按需拆分。
- 默认 main 分支，绿色运行、按需安装依赖、配置和日志不提交。
- 版本更新保留用户数据。未经 Windows 实测的功能明确标记。

## 分支管理约定

- 日常开发和维护只在 `main` 直接修改与提交，不创建功能分支或 PR；只有仓库所有者明确要求时才例外。
