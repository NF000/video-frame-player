# Windows 桌面视频逐帧播放器

[![tests](https://github.com/NF000/video-frame-player/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/NF000/video-frame-player/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![Windows 64-bit](https://img.shields.io/badge/Windows-64%20bit-blue.svg)](https://www.microsoft.com/windows/)

基于 **Python + PySide6 + libmpv** 的本地视频逐帧查看 / 分析工具，仅支持 **Windows 64 位**。所有处理都在本地完成，不访问网络。

仓库：<https://github.com/NF000/video-frame-player> · 贡献指南：[CONTRIBUTING.md](CONTRIBUTING.md)

> 当前版本 **0.5.0**（唯一来源 `player/app_meta.py`）。窗口标题始终带版本号，
> 可一眼确认运行的是不是最新一次构建；打包 exe 也用同一版本号写启动日志。
>
> **0.5.0 是播放内核迁移版**：从 VLC 3.0 换到 libmpv 0.42（LGPL 构建）。
> 冷启动从最坏 78 秒降到几十毫秒，帧后退从时间网格模拟变成 mpv 原生
> `frame-back-step`（VFR / 长 GOP 视频也精确）；VLC 运行时、插件缓存修复、
> 后台引导线程与模拟帧网格整块删除。UI / 控制器 / 存档状态机不变。
> 历史版本：0.3.0 加后台引导、0.3.1 加插件缓存修复、0.4.0 加毫秒刻度 /
> 时间码跳转 / 播完重播 / 控制器拆分。

## 功能

| 能力 | 说明 |
| --- | --- |
| 格式 | mp4 / mkv / avi |
| 播放控制 | 播放·暂停·停止、**单击视频画面切换播放/暂停**、进度条拖动（毫秒刻度）、音量 / 静音、0.5x / 1x / 2x / 3x 倍速 |
| 精确跳转 | 进度条右侧输入框填时间码回车即跳：`HH:MM:SS.mmm` / `MM:SS.mmm` / `12.5`（秒）/ `480ms`，全角冒号逗号也认；非法字符（如 `²`）按格式错误处理，不会崩 |
| 播完重播 | 播放到结尾后再按空格 / 点画面，从当前集开头重新播放，不会卡在 Ended 死状态；播放列表最后一集播完只提示，不空转 |
| 出错提示 | 播放引擎进入 Error 状态时状态栏给出「无法播放 X：文件可能损坏，或缺少对应解码器」，同一文件只报一次，日志留 ERROR 现场 |
| 逐帧 | **暂停时** `←` / `→` 单帧后退 / 前进；mpv 原生 `frame-back-step`，状态栏显示帧号与 fps |
| 快进 | **播放时** `←` / `→` 前后跳转 5 秒，无需先暂停 |
| 文件夹播放 | 选父文件夹后**递归扫描所有层子文件夹**，按「目录层级 + 自然排序」排列（`ep2` 排在 `ep10` 前），自动播第一个、播完自动续播；双击列表或用上/下一个按钮切换 |
| 拖拽 | 拖入视频文件（自动把同目录视频排成列表）或拖入文件夹（递归载入全部视频） |
| 界面 | 单窗口 + 左侧播放列表，窗口可自由缩放，`F` 全屏 / `Esc` 退出 |
| 断点续播 | 自动记住上次的文件夹 / 视频 / 播放位置 / 倍速与音量，下次打开接着看；记录存**项目目录**、不写 C 盘（详见「观看记录」章节） |
| 流畅性 | **运行期 UI 主线程零 libmpv 调用**：所有 mpv 属性读写与播控都在唯一 worker 串行执行，每 50ms 采一份状态快照供界面读取；唯一例外是启动时在主线程同步构造一次 MPV 实例（约 8–120ms）。启动、切换视频、载入数百个文件、点击 / 快进都不会让界面「未响应」（详见「界面流畅性设计」） |
| 可观测性 | 项目内滚动文件日志、启动现场、UI 卡顿心跳告警；窗口标题带版本号，随时能确认跑的是哪次构建（详见「日志与排障」） |

## 操作方式

| 操作 | 作用 |
| --- | --- |
| `Space` / **鼠标左键单击画面** | 播放 / 暂停（播完状态下为「从头重播」） |
| `→` / `←` | 暂停态：单帧前进 / 后退（mpv 原生）；播放态：快进 / 快退 5 秒 |
| 时间码输入框 + `Enter` | 跳到指定位置；焦点在输入框时空格与方向键不触发快捷键 |
| `F` | 切换全屏 |
| `Esc` | 退出全屏 |

> 点击画面与空格键走同一个入口：后台正在切换视频时会忽略点击，避免和引擎抢状态。视频输出是嵌入 Qt 的原生子窗口，可能吞掉 Qt 的鼠标事件，因此点击检测用了「Qt 鼠标事件 + `WM_PARENTNOTIFY` 原生消息 + 40ms 轮询」三条互补通道，并在 250ms 内去重，保证全屏、嵌入播放时都能点得动。原生消息钩子对每条 Windows 消息只做极轻的整数比较，不会拖慢消息循环。

## 运行环境

- Windows 64 位；Python 3.12（推荐 conda 环境）
- 依赖的唯一来源是 `pyproject.toml`；`requirements.txt` 只做转发（`-e .[build]`），不再维护第二份清单
- **pip 依赖只有 PySide6**：`python-mpv` 是随项目分发的单文件绑定（`player/_vendor/mpv.py`），不走 pip

```bash
conda create -n video-player python=3.12 -y
conda activate video-player
python -m pip install -r requirements.txt
python main.py
```

## libmpv 运行时（必读）

`python-mpv` 只是 ctypes 绑定，**不自带 `libmpv-2.dll`**。仓库不含
`vendor/mpv/`（第三方二进制，已被 `.gitignore` 排除），clone 之后需提供运行时：

1. **项目内置（推荐，打包也走这条）**：下载 **LGPL 构建**的
   `mpv-dev-lgpl-x86_64`（<https://github.com/zhongfly/mpv-winbuild/releases>），
   把其中的 `libmpv-2.dll` 放到项目根下的 `vendor/mpv/`。
2. **环境变量**：`set VFP_MPV_LIB_DIR=D:\path\to\mpv`，该目录下直接放
   `libmpv-2.dll`。

查找优先级：`VFP_MPV_LIB_DIR` → 源码态 `<工程根>\vendor\mpv\` →
冻结态 `<exe 同级>\_internal\vendor\mpv\`（Nuitka 构建则是 exe 同级）。
**Python 与 DLL 必须同为 64 位**，否则加载会报 `WinError 193`。

> **加载路径绑定（安全加固）**：`prepare()` 校验通过后，把 DLL 绝对路径写进内部变量
> `VFP_MPV_DLL_PATH`，vendored `mpv.py` 在 Windows 上优先且只用这个路径调用 `CDLL`。
> 这样即使 PATH 上有同名 `mpv-2.dll` 也不会被抢先加载（名称混淆隐患，已由本地哨兵验证
> `find_library('mpv-2.dll')` 确实会命中 PATH 项）；加载路径与校验路径始终一致。
> 该变量由 `prepare()` 自动设置，用户无需手动配置。

> **许可证**：请务必用 **LGPL 构建**。mpv 默认是 GPL-2.0+，只有 LGPL
> 变体才能在本项目 MIT 源码下闭源分发而不背 GPL 源码义务。GPL 版
> `libmpv-2.dll` 约 116MB，LGPL 版约 98MB（都含完整解码器）。

## 打包成 exe

一键入口二选一（两者做同样的事：备份运行数据 → PyInstaller 构建 → 恢复运行数据）：

```bat
build\build_exe.bat          :: cmd
```
```powershell
.\build\build_exe.ps1        # PowerShell（可传 Python 路径作第一个参数）
```

产物：`dist\VideoFramePlayer\VideoFramePlayer.exe`（onedir 模式；目录名固定，不随版本号变化）。

**产物目录名只有一个来源**：`build/build_const.py` 的 `OUTPUT_NAME`（当前值 `VideoFramePlayer`，无版本后缀）。
`build_exe.spec`、`build_exe.bat`、`backup_runtime.py` 都从这里取名字或调用
`resolve_dist_dir()` 解析，改产物目录名不会留下任何写死的旧路径。解析顺序：

1. 显式传入的目录名（脚本参数）；
2. 环境变量 `VFP_DIST_DIR`；
3. `dist/VideoFramePlayer`（原样命名的产物）；
4. `dist/VideoFramePlayer*` 中 mtime 最新的一份（兼容旧版本化命名，如 `VideoFramePlayer-v0.3.1`；当前产物已不带版本后缀）。

`dist/` 还不存在（首次打包）视为正常，安静跳过；`dist/` 存在却对不上号则**报错退出**（`backup` 返回码 2），不会再出现「保险静默失效、构建输出一切正常」。想知道脚本会认哪个目录：

```bash
python build/build_const.py          # 打印解析到的分发目录，找不到就 exit 1
python build/build_const.py --name   # 只打印产物基名 VideoFramePlayer
```

**分发时必须把整个 `VideoFramePlayer` 文件夹一起给出**（含 `_internal\`，其中 `_internal\vendor\mpv\libmpv-2.dll` 是播放内核），只发单个 exe 会导致找不到 DLL。

> **运行数据也在这个文件夹里**：冻结态的数据根就是 exe 所在文件夹，观看记录 `session.json` 与日志 `logs\app.log` 都写在里面；整个文件夹搬到别的盘/机器时记录跟着走。把文件夹复制给别人之前，删掉 `session.json` 和 `logs\` 即可清除自己的观看进度与诊断记录。源码运行（`python main.py`）时两者写在工程根。

**重打包不会丢运行数据。** PyInstaller 会先清空分发目录，`build_exe.bat` 因此在打包前调用 `build\backup_runtime.py backup`、成功后调用 `restore`，把 `session.json*`（含 `.migrated`）和 `logs\app.log*` 暂存到项目内 `.tmp\build-backup\` 再放回。备份失败会**中止构建**（否则 PyInstaller 清空目录后观看数据真的丢了还打印 Done）。每次备份写 `manifest.json`，只恢复本次真正备份到的文件，不会把陈旧存档带回新产物；目标文件比备份更新时也不覆盖。打包失败时备份仍保留，可手动恢复：

```bash
python build/backup_runtime.py restore
```

> **改完源码一定要重新打包。** `dist\` 里的 exe 是上次打包时的快照，不会随源码自动更新。改了功能却仍运行旧 exe，会表现为「新功能没生效」。可用 `VideoFramePlayer.exe` 的修改时间确认是否为最新一次打包产物。

打包用哪个 Python，**只认当前激活的环境**，不写死路径、不留额外配置文件：

1. 第一个命令行参数：`build_exe.bat "D:\your\env\python.exe"`（一次性覆盖，不落盘）
2. 当前激活的 conda 环境：`%CONDA_PREFIX%\python.exe`
3. 当前激活的 venv / uv 环境：`%VIRTUAL_ENV%\Scripts\python.exe`
4. PATH 中的 `python`

先在终端激活你的 conda / uv 环境（`conda activate video-player` 或激活 `.venv`），再跑脚本。
**不设全局 `PYTHON_EXE`，也不建项目内 Python 路径文件**——Python 来源只有一个，
换环境只需重新激活，其他项目完全不受影响，出问题也好排查。

`build_exe.spec` 同样会读取 `VFP_MPV_LIB_DIR` 决定打包时复制哪份 DLL；未设置时取 `vendor/mpv/`。

### 打包坑点

- 64 位 Python 必须配 64 位 `libmpv-2.dll`，位数不一致直接 `WinError 193`。
- 用 onedir 而非 onefile：99MB DLL 每次解压到临时目录会显著拖慢启动；实测 onedir 产物 **183MB**（初版 216MB → 打包层瘦身省 33MB / 15%；更早的 VLC 版 263MB），其中 libmpv DLL 99MB、PySide6 目录约 67MB（含 `opengl32sw.dll` 软件渲染后备 20MB）、Python 运行时散文件约 14MB、shiboken6 约 2MB，exe 本体仅 2.3MB。
- 想要更小的单文件需上 Nuitka onefile + 精简解码器的自定义 libmpv；本机未装 Nuitka，且项目没有跨平台 / 极致包体需求，故保留 onedir（删文件夹即卸载，双击即用）。
- 只分发 LGPL 构建的 DLL；GPL 版会引入源码披露义务。
- conda 环境的 `ffi-8.dll` / `libbz2.dll` / `liblzma.dll` 放在 `Library\bin`，PyInstaller 分析不到，spec 里已显式带上（python-mpv 走 ctypes，`ffi-8.dll` 尤其关键）。
- `console=False` 时看不到任何异常，调试期可临时改成 `True`；`upx=False` 保持不动，UPX 压缩 Qt / libmpv 的 DLL 容易损坏。

## 目录结构

```
main.py                     程序入口（日志初始化 → Qt → 同步初始化引擎）
player/app_meta.py          版本号 / 窗口标题的唯一来源
player/log_setup.py         控制台 + 项目内滚动文件日志、启动现场
player/mpv_runtime.py       libmpv DLL 定位、PATH 注入与绝对路径绑定（必须在 import mpv 之前）
player/engine.py            播放引擎公共契约（EngineError / SUPPORTED_SUFFIXES）
player/mpv_engine.py        libmpv 引擎：后台串行 worker + 50ms 状态快照 + 原生帧步进
player/_vendor/mpv.py       python-mpv 单文件绑定（第三方源码，LGPL 随 DLL）
player/frames.py            帧序号与 fps 校准；步进调用引擎原生命令
player/playlist.py          递归扫描、自然排序、播放列表
player/session.py           观看记录：路径解析 / 旧存档搬迁 / 容错读写 / 后台合并写 / 原子替换
ui/timecode.py              时间码解析 / 格式化（HH:MM:SS.mmm ↔ 毫秒，纯函数）
ui/session_flow.py          写盘节流 + 断点恢复状态机（纯逻辑，可脱离 Qt 单测）
ui/playlist_controller.py   播放列表控制器：切集 / 播完自动续播 / 高亮
ui/session_controller.py    会话控制器：存档、节流写盘、断点恢复与后台扫描
ui/main_window.py           主窗口：布局、快捷键、拖拽、信号接线、刷新循环
ui/video_widget.py          原生窗口句柄 + 点击画面检测
build/build_const.py        产物目录名的唯一来源 + 解析器 + 命令行
build/build_exe.spec        PyInstaller 配置（onedir + libmpv DLL datas）
build/build_exe.bat         一键打包（运行数据备份 / 恢复）
build/backup_runtime.py     打包前后搬运 session.json 与 logs
tests/                      单元测试（假引擎 + offscreen Qt，无需真实 mpv）
tests/e2e/e2e_session.py    真实引擎两进程断点验证（手工运行）
.github/workflows/tests.yml  CI：Windows + Python 3.12 跑单测、打包脚本单测与 compileall
pyproject.toml              包元数据与依赖的唯一来源（版本号动态读 player.app_meta）
LICENSE                      MIT（仅覆盖本仓库源码；分发的 libmpv DLL 是 LGPL）
licenses/COPYING.LGPL-2.1    LGPL-2.1 官方全文（随 DLL 分发）
licenses/COPYING.GPL-2.0     GPL-2.0 官方全文（python-mpv 双许可之一）
requirements.txt             pip 转发到 pyproject（`-e .[build]`）
vendor/mpv/                 （不入库）LGPL 版 libmpv-2.dll
```

> `dist/`、`output/`、`build/*/`、`.tmp/`、`vendor/mpv/` 均不入库，规则见 `.gitignore`。

## 许可证

本仓库自有源码采用 **MIT**，见 `LICENSE`。第三方的许可证单独列出：

| 组件 | 许可证 | 文本位置 |
| --- | --- | --- |
| `libmpv-2.dll` | LGPL（zhongfly LGPL 构建，<https://github.com/zhongfly/mpv-winbuild>） | `licenses/COPYING.LGPL-2.1` |
| `player/_vendor/mpv.py`（python-mpv 1.0.8） | GPL-2.0+ 或 LGPL-2.1+ 双许可 | `licenses/COPYING.GPL-2.0`、`licenses/COPYING.LGPL-2.1` |

打包时 spec 会把这两份全文复制进 `_internal/licenses/`，**分发时请连同整个文件夹一起给出**，不要只发 exe。再分发 LGPL 组件时需遵守 LGPL 条款，并提供该构建的源码获取方式（上游地址见上表）。GPL 版 `libmpv-2.dll` 会引入源码披露义务，本项目不使用。

## 持续集成

`.github/workflows/tests.yml` 在 push / PR 时跑：Windows + Python 3.12 装 `PySide6` 后以 `QT_QPA_PLATFORM=offscreen` 执行全部单元测试（不需要 mpv 运行时）、`compileall` 全量语法检查；另有独立 job 只跑打包相关脚本的测试（不装 GUI 依赖），保证打包脚本的改动同样有人守。

## 界面流畅性设计

原来的 VLC 方案里，视频输出嵌成 Qt 原生子窗口，vout 线程渲染 / SetParent 时会等待主线程处理窗口消息；若主线程此刻又持有 libvlc 的 player / input 锁，两边可能互等，表现为窗口「未响应」。迁移到 libmpv 后这套锁风险不复存在，但**「运行期 UI 主线程零引擎调用」的架构被保留下来**——它同时防住了 ctypes 调用阻塞与 Qt 消息循环互等，代价只是状态最多滞后 50ms。唯一例外是窗口 show 之后在主线程**同步构造一次** MPV 实例（实测 8–120ms）：此时还没有播放任务，也不会与 worker 并发；该构造不再需要 VLC 时代后台引导线程处理 78 秒插件扫描。

`player/mpv_engine.py` 保证 **运行期 UI 主线程永不直接调用 mpv**（启动构造那一次除外）：

| 层 | 职责 |
| --- | --- |
| 后台 worker（唯一线程） | 串行执行全部 mpv 属性读写与命令：打开 / 停止 / 释放、播放暂停、seek、单帧步进、倍速、音量；`time-pos` / `duration` / `pause` 等只读查询同样在这里采样 |
| 状态快照 | worker 每 50ms 采一次状态；主线程只读加锁复制的缓存副本，状态最多滞后一个采样周期 |
| heavy 标记 | 打开 / 停止 / 释放期间 `is_busy()` 为 True，UI 跳过刷新；轻量控制不触发 busy，连点不会被吞 |
| Qt 信号 | 引擎回调（含 mpv 的 `end-file` 事件）转成 queued signal 回主线程，绝不在回调里碰引擎 API 或控件 |

点击画面的 `WM_PARENTNOTIFY` 钩子会被 Qt 用于**每一条** Windows 消息，因此对非目标消息只做一两次整数比较就返回，不构造对象、不抛异常；40ms 轮询也只在「左键按下边沿 + 窗口激活 + 光标在画面内」时才上报。

> 断点恢复的状态机已抽到 `ui/session_flow.py`：写盘节流判定、两阶段 seek、重试计数、扫描 token、用户取消都是不依赖 Qt / 引擎的纯 Python 类，可单独单测。
>
> `main_window.py` 不再是「什么都管」的单体：播放列表（切集 / 播完续播 / 高亮）在 `ui/playlist_controller.py`，存档与恢复（含后台扫描、两阶段 seek 驱动）在 `ui/session_controller.py`。两者都通过窄宿主接口回看窗口，各自有独立单测（`test_playlist_controller.py` / `test_session_controller.py`，用 FakeHost 替身，不构造 MainWindow）。

### 评审修复决策记录

| 编号 | 原规格 | 采用方案 | 理由与验证依据 |
| --- | --- | --- | --- |
| R1 | 控制器「只通过 3–6 个宿主接口」回看窗口、可脱离主窗口单测（README 旧表述） | 保留 session 控制器现有细粒度宿主接口（约 12 个），不硬压缩；补齐 `test_session_controller.py` 独立单测 | 接口数由职责决定，强压只会把状态塞进不透明 blob。真正要守的是「不依赖 MainWindow」，已由 FakeHost 单测钉住。 |
| R2 | 主窗口「从 1060 行降到约 880 行」（旧表述） | 更正为「从 1191 行降到 921 行」 | 原数字与实际对不上；按 `wc -l` 实测纠正（921 为 v0.5.0 迁移后实测值）。 |
| R3 | 「焦点在时间码输入框时空格与方向键不触发快捷键」 | `F` 全屏不受该守卫影响 | 原实现连 `F` 也拦截，超出规格且是功能回退。 |
| R4 | 「dist 不存在安静跳过；存在但对不上号报错退出」 | backup 安静跳过、根存在但解析失败必抛错，两者对齐 | 原实现两套行为；新增守门测试。 |
| R5 | 「报错退出，不再出现保险静默失效」 | `build_exe.bat` 备份失败改为 `exit /b 1` 中止构建 | 原实现备份失败继续，PyInstaller 清空目录后观看数据实际丢失仍打印 Done。 |
| R6 | 「产物目录名只有一个来源 build_const」 | bat 写死的 `EXENAME` 删除，改 `--name` 探测；探测临时文件从 `%TEMP%` 移到项目内 `.tmp/` | `%TEMP%` 违反「运行数据不出项目目录」。 |

### 内核迁移决策记录（v0.5.0）

双引擎对比实测留档（迁移中间态，同一 10 秒 / 30.1fps 测试片、同一 seek 点 5000ms、暂停态后退一帧；VLC 后端已在 Step3 删除，数字在此固化以便复核）：

| 后端 | 实例创建 | 媒体就绪 | seek 误差 | 帧后退 | 后退方式 |
| --- | --- | --- | --- | --- | --- |
| mpv（LGPL 0.42） | 81.5ms | 402.7ms | +67ms | 34ms（期望 33.22ms） | 原生 `frame-back-step` |
| VLC（3.0.24，已删） | 140.2ms（热缓存；冷启动 78 秒） | 101.6ms | 0ms | 33ms（期望 33.22ms） | 时间网格 seek 模拟 |

两者帧后退精度相当（都在 1 帧内）；mpv 的收益在冷启动与原生后退语义，seek 误差来自 exact seek 落点，非缺陷。

| 编号 | 原规格 / 现状 | 采用方案 | 理由与验证依据 |
| --- | --- | --- | --- |
| M1 | VLC 引擎（冷启动 78 秒 / 143MB 插件目录 / 模拟帧后退） | 换成 libmpv 0.42 + python-mpv 单文件绑定 | Spike 实测：实例创建 7.9–118ms、媒体就绪 80–403ms；`frame-back-step` 在 30fps 测试片上精确后退 33.33ms。双引擎对比（同一 10s/30fps 片、同一 seek 点 5000ms、暂停态后退）结果留档于上方表格；对比脚本依赖已删除的 VLC 后端，属迁移中间产物，不入库（README 只留可复核的数字）。 |
| M2 | 四步路线 Step2「`VFP_ENGINE=mpv\|vlc` 双引擎共存、老路径保留」 | 默认 mpv；VLC 后端对比验证通过后于 Step3 整块删除，环境变量保留为显式入口 | Step2 是**迁移中间态**，Step3 才要求删旧代码——两者按序执行后 VLC 后端必然不保留，这是路线的预期终点而非遗漏。长期维护两套后端会放大契约漂移风险；显式设 `vlc` 给出「已移除」提示而非静默回退。 |
| M3 | UI 侧符号 `ui.main_window.VlcEngine` 被 20+ 测试 patch | 保留符号名，指向 `engine_selector.select_engine` 工厂 | UI、控制器、存档状态机与测试替身一行不改；换内核对上层透明。 |
| M4 | Step3「删掉模拟帧网格」 | 删除的是 `n × (1000/fps)` **时间网格模拟后退逻辑**；`FrameGrid` 作为帧号 / fps 显示组件保留，`step_backward()` 改调引擎 `previous_frame()` | mpv 原生 `frame-back-step` 在 VFR / 长 GOP 也精确；UI 与控制器接口零变化，`test_frames.py` 改为验证原生调用。删除的是模拟算法，不是整个组件——否则帧号显示也要重写。 |
| M5 | `MainWindow` 的 78 秒后台引导线程 + 进度看门狗 + `_BootBridge` | 整块删除，初始化同步完成 | mpv 构造几十毫秒；删掉约 80 行并发代码与竞态面。`init_engine(background=...)` 参数保留兼容 e2e 脚本但不再改变行为。 |
| M6 | GPL 版 `libmpv-2.dll`（116MB）+ GPL 源码义务 | 改用 zhongfly/mpv-winbuild 的 LGPL 构建（98MB） | MIT 项目可合规闭源分发。体积收益小于早期估算（DLL 含完整解码器），但启动与帧精度收益确定。 |
| M8 | 四步路线 Step4「最终单文件约 80MB」 | 保留 PyInstaller onedir，实测 183MB（初版 216MB、旧版 263MB） | 80MB 估算建立在「精简 libmpv」假设上；实际 LGPL DLL 就有 98MB，onefile 反复解压反而更慢。本机无 Nuitka，且项目无极致包体需求，按「删文件夹即卸载」习惯保留 onedir。此项**未达成原数字目标**，属已知偏差而非实现遗漏。 |
| M9 | 216MB 产物中混进大量未使用组件 | `build_exe.spec` 在 `Analysis` 后按名字过滤 `a.binaries` / `a.datas`，删掉 Qt6 Quick/Qml/Pdf 系列 DLL、翻译包、无用的网络库（ssl/OpenSSL/QtNetwork/_hashlib）与插件，产物降到 183MB | spec 的 `excludes` 只挡 Python 模块，挡不住 PySide6 hook 收集的 Qt 二进制家族。实测 Core/Gui/Widgets/Svg/OpenGL 只互相依赖，不碰被删项；项目全代码零网络与 hashlib 调用，删网络库后 hashlib 走纯 Python 回退。178 单测全绿，打包 exe offscreen 启动日志显示引擎构造 89.85ms、DLL 定位正常，功能与性能零损失。**未动任何业务代码**。2026-12-06 重新打包验证时发现 `imageformats/qpdf.dll`（PDF 图像解码插件，42KB）漏网，已补入过滤规则；重打包后 binaries 121→103、禁用家族零残留，offscreen 冒烟引擎构造 69.70ms、DLL 定位正常，产物仍 183MB。 |
| M7 | `SessionStore` 的 writer 线程无显式停止入口 | 新增 `close()` 投递退出哨兵；测试 tearDown 调用 | 同进程反复创建 store 时线程累积，实测会触发 `Fatal Python error: Aborted`；加 `close()` 后 178 测试稳定全绿。 |

### 审计修复决策记录（v0.5.0 后）

| 编号 | 审计发现 | 采用方案 | 理由与验证依据 |
| --- | --- | --- | --- |
| A1 | `SessionState.from_dict()` 的 `_int` 只捕获 TypeError/ValueError，存档被手改成 `1e400` 时 `int(inf)` 抛 OverflowError，破坏 `load()` 的静默降级承诺 | `_int` 捕获 OverflowError；`load()` 的 JSON 解析从 `JSONDecodeError` 放宽到 `ValueError`（顺带兜住 Python 3.11+ 的超长整数限制） | 原路径实测可达；修复后 `1e400` 与 5000 位整数存档都降级为无害值 / 无记录。新增 2 个回归测试。 |
| A2 | `parse_timecode('²ms')` 抛 ValueError：`'²'.isdigit()` 为真但 `int('²')` 失败，与「解析失败返回 None」承诺不符 | 新增 `_ascii_digits()` 只认 ASCII 0–9，替换 3 处 `isdigit()`；`int()` 再兜 ValueError（超长数字串） | 输入来自用户手填，必须在 UI 层就安全返回 None；实测上标数字、全角数字、5000 位数字全部返回 None。新增 2 个回归测试。 |
| A3 | `format_timecode` / `format_clock` 传 inf 抛 OverflowError，异常时长下可能让状态栏崩掉 | 新增 `_safe_ms()` 统一收敛，非法值按 0 显示 | 显示函数不该成为崩溃点；实测 `1e400` / nan / 非数字都返回时间零点。新增 1 个回归测试。 |
| A4 | 多处注释/测试名仍在用 VLC 描述当前行为（代码早已迁移 libmpv）；分发目录残留冒烟测试的 `session.json` 与 `logs/app.log` | 清理描述当前行为的注释与测试命名；保留迁移历史对比、`VFP_ENGINE=vlc` 兼容提示与历史留档（项目惯例）；删除分发目录残留数据 | 历史记录按原样保留可复核；分发包若不清理会把自己的观看记录送出去——**必须在 backup→restore 之后清理**，否则 restore 会把旧数据带回来。 |
| A5 | 二次审计发现 `_float` 仍只捕获 TypeError/ValueError：超大 Python int（`10**400`，可由 `from_dict()` 直接传入）转 float 抛 OverflowError；`inf` / `nan` 不抛却被 `min/max` 收敛成 4.0，损坏值被当成「合法倍速」恢复 | `_float` 捕获 OverflowError；非有限值用 `math.isfinite()` 拒绝，统一回默认值 1.0；正常越界仍收敛到 0.25–4.0 | 倍速直接送进播放引擎，非有限值比默认值更危险；字段损坏回默认值与 `_int` 语义一致。新增 1 个回归测试（5 种非法值 + 2 种合法越界）。 |

### 启动阶段（v0.5.0 起）

旧版「刚打开就未响应」的根因是 VLC 的 `libvlc_new()` 同步扫描 360 个插件 DLL（隔天冷启动实测 78 秒）。0.3.0 用后台引导线程缓解，0.3.1 用插件缓存修复进一步压到 0.1 秒量级。v0.5.0 换内核后这一整块复杂度**被删除**：

| 阶段 | 所在线程 | 实测耗时 |
| --- | --- | --- |
| 窗口 show / 取 `winId()` | GUI 主线程 | 立即可见 |
| `mpv_runtime.prepare()` → `import mpv` → `MPV(wid=...)` | GUI 主线程（同步） | 实例创建约 8–120ms |
| `open()` → 首帧就绪 | 引擎 worker | 媒体就绪约 80–400ms（同一测试片） |

引擎构造日志写成分段形式：`mpv 引擎构造耗时 [线程名]: 定位 … | import … | libmpv 实例 … | 合计 …`，哪一段慢一目了然。就绪后状态栏直接显示操作提示，不再有「正在加载插件」的等待态。

## 日志与排障

打包 exe 是 `console=False` 的 GUI 程序，`stderr` 没有控制台可去。因此 `main.py` 在构造 Qt / 引擎之前先装日志：控制台 INFO、文件 DEBUG，UTF-8，2MB × 3 份滚动。

| 形态 | 日志路径 |
| --- | --- |
| 源码运行 | `<工程根>\logs\app.log` |
| 打包 exe | `<exe 所在分发文件夹>\logs\app.log` |
| `VFP_DATA_DIR` 覆盖 | `<VFP_DATA_DIR>\logs\app.log` |

启动会写一份现场：版本号、Python 版本、系统、是否冻结态、数据根、日志 / 存档路径及关键环境变量；引擎就绪后记录引擎类型与运行时目录，退出再写一条分隔线，方便按会话切分。

**引擎构造分段耗时**：`mpv 引擎构造耗时 [线程名]: 定位 … | import … | libmpv 实例 … | 合计 …`。若「定位」异常偏大，多半是 `libmpv-2.dll` 放错位置；若「import」失败，通常是位数不匹配或缺 DLL 依赖。

**UI 卡顿心跳**：200ms 刷新定时器在每一拍开头检查距上次刷新的间隔，超过 2 秒就写一条 `UI 主线程疑似卡顿` 的 WARNING 并带上停顿毫秒数。即使没开外部诊断工具，卡过一次也会留下证据（系统休眠 / 断点调试也可能触发，看时间戳即可分辨）。

遇到「未响应」时：

1. 先看窗口标题的版本号；**0.4.0 及更早**的启动阶段卡顿是 VLC 插件扫描的已知问题，换 0.5.0+ 即可；
2. 打开上表的 `app.log`，找 `mpv 引擎构造耗时`（启动慢）与 `UI 主线程疑似卡顿`（运行中卡），连同前后 WARNING / ERROR 记下时间点；
3. 需要线程级堆栈时，用本机 `.tmp/diag/watch_freeze.py` 配合 py-spy 在卡住时 attach 打包 exe，把 dump 结果一起留档（本机诊断工具在 `.tmp/`，不入库）；
4. 重打包时日志由 `build_exe.bat` 自动备份，不会因 PyInstaller 清空目录而丢失。

> 日志只写本地，无任何网络上报；目录不可写 / 文件损坏时退回纯控制台，绝不影响启动。

## 观看记录 / 断点续播

关掉软件后，下次打开会自动回到上次的视频和播放位置，不用重新找。

- **记录内容**：当前文件夹（递归播放列表）、正在播放的视频、播放位置、倍速、音量、静音状态，以及退出时是否正在播放。
- **恢复行为**：启动后自动重建播放列表、定位到上次那一集并跳到断点。退出时正在播放 → 恢复后继续播放；退出时是暂停 → 恢复后停在断点，按空格或点击画面继续。状态栏会提示「已恢复上次观看」。
- **失效容错**：视频被移动/删除、文件夹不可读、记录损坏 / 版本不符 / 字段数值溢出（如手改成 `1e400`）或出现非有限倍速，都只是跳过恢复或收敛为默认值，不弹框、不影响启动。
- **不跳到片尾**：上次停在结尾 2 秒内时从头播，避免一打开就触发「播完自动续播」跳到下一集。
- **状态文件**：UTF-8，几百字节，默认写在**项目自身目录**，不写 C 盘。删除该文件即可清除记录；把里面的 `auto_resume` 改成 `false` 可临时关闭自动恢复。

### 运行数据位置（D5）

| 形态 | 数据根 | 存档路径 |
| --- | --- | --- |
| 源码运行 `python main.py` | 工程根 | `<工程根>\session.json` |
| 打包 exe（onedir） | exe 所在分发文件夹 | `dist\VideoFramePlayer\session.json` |
| 显式设置 `VFP_DATA_DIR` | 环境变量指定的目录 | `<VFP_DATA_DIR>\session.json` |

`VFP_DATA_DIR` 是唯一的逃生口，用于只读介质 / 权限受限的部署。**不设置时绝不会落到** `%APPDATA%`、`%LOCALAPPDATA%`、`%TEMP%` 或 `Path.home()`；`.gitignore` 已忽略 `session.json` 及其临时/归档文件，clone 后不会继承别人看到哪一集。

**旧存档一次性搬迁**：从旧版（存档在 `%APPDATA%\VideoFramePlayer\session.json`）升级后，首次启动会自动把旧存档复制到新位置，并把原文件改名为 `session.json.migrated` **保留作备份**（不删除、不覆盖已有的新存档、不解析内容）。搬迁失败只记日志，绝不影响启动。

**如何确认功能确实在运行**：正常关闭一次软件后，按上表找到 `session.json`，确认存在、`position_ms` 是刚才的播放位置；重开时状态栏应出现「已恢复上次观看」。如果新位置没有文件，说明运行的是**未包含该功能的旧 exe**，需要重新打包 —— 窗口标题的版本号与 `logs\app.log` 启动现场里的「数据根」可用来确认跑的是哪次构建、数据写到哪。

### 为什么不影响流畅度

| 措施 | 说明 |
| --- | --- |
| 异步写盘 | 播放期间的状态写入全在后台 daemon 线程，主线程只投递快照，磁盘 I/O 为零；`close()` 可显式停线程 |
| 5 秒节流 + 合并 | 每 5 秒最多写一次；位置变化不足 1 秒且无其它改动就跳过；连续快照只保留最新一份 |
| 原子替换 + 序号 | 临时文件 + `os.replace`，崩溃不留半个 JSON；带单调序号，退出时的最终快照不会被后台旧快照覆盖 |
| 延迟恢复 | 窗口显示、引擎就绪后再读记录（延迟 400ms），首帧不读盘、不扫目录 |
| 后台重建列表 | 恢复时的文件夹递归遍历在后台线程，结果经 Qt 信号回主线程，几百个视频也不冻结界面 |
| 两阶段 seek 校验 | VLC 时代 `set_time()` 会「乐观」成功再被 demux 冲回 0；mpv 上大概率不需要，但状态机保留作为跨后端保险：提交 seek 后隔一拍校验，未落地就重新提交 |
| 恢复期不覆盖存档 | 断点未确认落地前不写盘，避免恢复异常时把上次的真实进度覆盖成 0 |
| 退出不等待 | 关窗时同步写一次最终快照（<1ms），不等后台队列 |

> 记录的是「上次会话」，不是每个视频各自的历史进度：逐帧分析时重新打开某一集通常是想从头看，自动跳转反而会干扰。

## 回归测试

```bash
conda activate video-player
python -m unittest discover -s tests -v
```

全部 **189 个单元测试**在 offscreen Qt 平台下运行，约 5 秒，不需要真实 mpv 运行时、视频文件或网络。

```bash
# 无显示器 / CI 环境的等价跑法
set QT_QPA_PLATFORM=offscreen
python -m unittest discover -s tests
```

CI 见 `.github/workflows/tests.yml`：`windows-latest` + Python 3.12 跑上面这套；另外单独一个 job 只跑打包相关脚本的测试（不装 PySide6），并做一次 `compileall`。

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_mpv_engine.py` | 假 mpv 模块验证后台串行队列、heavy / light busy、状态快照、结束事件、`frame-back-step` 原生调用、release 后拒收任务 |
| `tests/test_engine_selector.py` | 默认 mpv、显式 vlc 的移除提示、未知引擎报错 |
| `tests/test_engine_boot.py` | 同步初始化即接线、失败提示、幂等、关窗释放引擎 |
| `tests/test_frames.py` | fps 校准、帧序号维护、原生单帧前进 / 后退、命令失败不误减帧序号 |
| `tests/test_session_controller.py` | 会话控制器独立单测（FakeHost + 假存档，不构造 MainWindow） |
| `tests/test_session.py` | 假引擎跑完整恢复链路、存档容错（含 `1e400` / `10**400` 溢出、非有限倍速与超长整数）、异步合并写、数据根与旧存档搬迁 |
| `tests/test_playback_states.py` | Error 状态每个文件只报一次、播完重播、进度条毫秒刻度、时间码跳转与编辑守卫 |
| `tests/test_playlist_controller.py` | 切集控制器：Ended 只消费一次、手动停止不续播、busy 跳过、上 / 下一个 |
| `tests/test_timecode.py` | 时间码解析与格式化、全角冒号逗号、往返一致、非 ASCII 数字拒绝、inf / nan 显示降级 |
| `tests/test_build_const.py` | 产物目录解析优先级、dist 根缺失安静跳过、CLI 退出码与守门断言 |
| `tests/test_video_click.py` | 点击画面三条检测通道、去重、主窗口接线 |
| `tests/test_session_flow.py` | 写盘节流判定、两阶段 seek 状态机、取消 / 中止 / 重试耗尽 |
| `tests/test_playlist.py` | 自然排序、多层目录分组、递归扫描、不可读目录容错 |
| `tests/test_app_support.py` | 版本号标题、文件日志幂等 / 滚动 / 不可写降级、启动现场 |
| `tests/test_build_backup.py` | 模拟 PyInstaller 清空分发目录后的备份 / 恢复 |
| `tests/test_mpv_runtime.py` | DLL 目录定位、校验后绝对路径绑定 `VFP_MPV_DLL_PATH`、缺失 DLL 不误绑定 |

### 真实引擎端到端（手工）

`tests/e2e/e2e_session.py` 是**手工脚本**（文件名不以 `test_` 开头，不会被 discover 收集）：两个独立进程分别负责保存与恢复，模拟「今天关掉、明天打开」。测试用的 14 秒 WAV 由标准库即时生成到 `.tmp/e2e/data`，不入库二进制；`VFP_DATA_DIR` 与 `APPDATA` 都被隔离，绝不碰真实旧存档。脚本用 `init_engine()` 同步初始化真实引擎便于顺序断言。

```bash
conda activate video-player
python tests/e2e/e2e_session.py save      # 期望 SAVE_OK = True
python tests/e2e/e2e_session.py restore   # 期望 RESUME_OK = True
```

可用 `VFP_DATA_DIR` 指定两轮共享的数据根。恢复成功的判据：全新进程里播放位置回到约 8 秒、状态栏出现「已恢复上次观看」。
