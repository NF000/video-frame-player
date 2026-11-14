# Windows 桌面视频逐帧播放器

基于 **Python + PySide6 + python-vlc** 的本地视频逐帧查看 / 分析工具，仅支持 **Windows 64 位**。所有处理都在本地完成，不访问网络。

仓库：<https://github.com/NF000/video-frame-player>

> 当前版本 **0.3.1**（唯一来源 `player/app_meta.py`）。窗口标题始终带版本号，
> 可一眼确认运行的是不是最新一次构建；打包 exe 也用同一版本号写启动日志。
> 0.3.0 起 VLC 实例创建移到后台线程，冷启动不再让窗口「未响应」；
> 0.3.1 起打包时自动修复 VLC 插件缓存，冷启动不再需要全量扫描 360 个 DLL。

## 功能

| 能力 | 说明 |
| --- | --- |
| 格式 | mp4 / mkv / avi |
| 播放控制 | 播放·暂停·停止、**单击视频画面切换播放/暂停**、进度条拖动、音量 / 静音、0.5x / 1x / 2x / 3x 倍速 |
| 逐帧 | **暂停时** `←` / `→` 单帧后退 / 前进，状态栏显示帧号与 fps |
| 快进 | **播放时** `←` / `→` 前后跳转 5 秒，无需先暂停 |
| 文件夹播放 | 选父文件夹后**递归扫描所有层子文件夹**，按「目录层级 + 自然排序」排列（`ep2` 排在 `ep10` 前），自动播第一个、播完自动续播；双击列表或用上/下一个按钮切换 |
| 拖拽 | 拖入视频文件（自动把同目录视频排成列表）或拖入文件夹（递归载入全部视频） |
| 界面 | 单窗口 + 左侧播放列表，窗口可自由缩放，`F` 全屏 / `Esc` 退出 |
| 断点续播 | 自动记住上次的文件夹 / 视频 / 播放位置 / 倍速与音量，下次打开接着看；记录存**项目目录**、不写 C 盘（详见「观看记录」章节） |
| 流畅性 | **UI 主线程零 libvlc 调用**：连引擎构造（`libvlc_new` 冷启动加载 360 个插件 DLL，实测可达 78 秒）都在后台线程；运行时所有 VLC 操作（含状态查询）在唯一 worker 串行执行，每 50ms 采一份状态快照供界面读取；启动、切换视频、载入数百个文件、点击 / 快进都不会让界面「未响应」（详见「界面流畅性设计」） |
| 可观测性 | 项目内滚动文件日志、启动现场、UI 卡顿心跳告警；窗口标题带版本号，随时能确认跑的是哪次构建（详见「日志与排障」） |

## 操作方式

| 操作 | 作用 |
| --- | --- |
| `Space` / **鼠标左键单击画面** | 播放 / 暂停 |
| `→` / `←` | 暂停态：单帧前进 / 后退；播放态：快进 / 快退 5 秒 |
| `F` | 切换全屏 |
| `Esc` | 退出全屏 |

> 点击画面与空格键走同一个入口：后台正在切换视频时会忽略点击，避免和 libvlc 抢状态。Windows 上 VLC 会把视频输出嵌成原生子窗口，可能吞掉 Qt 的鼠标事件，因此点击检测用了「Qt 鼠标事件 + `WM_PARENTNOTIFY` 原生消息 + 40ms 轮询」三条互补通道，并在 250ms 内去重，保证全屏、嵌入播放时都能点得动。原生消息钩子对每条 Windows 消息只做极轻的整数比较，不会拖慢消息循环。

## 运行环境

- Windows 64 位；Python 3.12（推荐 conda 环境）
- 依赖见 `requirements.txt`

```bash
conda create -n video-player python=3.12 -y
conda activate video-player
python -m pip install -r requirements.txt
python main.py
```

## VLC 运行时（必读）

`python-vlc` 只是 ctypes 包装，**不自带 `libvlc.dll`**。仓库不含 `vendor/vlc/`（约 143MB 第三方二进制，已被 `.gitignore` 排除），clone 之后需任选一种方式提供运行时：

1. **项目内置（推荐，打包也走这条）**：下载 VLC 官方 **Windows 64 位 zip 便携版**，把解压目录里的 `libvlc.dll`、`libvlccore.dll` 和整个 `plugins/` 放到项目根下的 `vendor/vlc/`。
2. **环境变量**：`set VLC_LIB_DIR=D:\path\to\vlc`，该目录下同样需要 `libvlc.dll`、`libvlccore.dll` 和 `plugins/`。
3. **系统 VLC**：安装 64 位 VLC 桌面版到默认路径。

查找优先级：`VLC_LIB_DIR` → `vendor/vlc/` → 系统 VLC。**Python 与 VLC 必须同为 64 位**，否则加载 DLL 会报 `WinError 193`。

> 可选优化：用 VLC 便携包里的 `vlc-cache-gen.exe` 在 `plugins/` 生成 `plugins.dat` 插件缓存，可明显缩短冷启动时扫描数百个插件 DLL 的时间。

## 打包成 exe

```bat
build\build_exe.bat
```

产物：`dist\VideoFramePlayer\VideoFramePlayer.exe`（onedir 模式）。

**分发时必须把整个 `VideoFramePlayer` 文件夹一起给出**（含 `_internal\` 与 `plugins\`），只发单个 exe 会导致 VLC 找不到解码插件。

> **运行数据也在这个文件夹里**：冻结态的数据根就是 exe 所在文件夹，观看记录 `session.json` 与日志 `logs\app.log` 都写在里面；整个文件夹搬到别的盘/机器时记录跟着走。把文件夹复制给别人之前，删掉 `session.json` 和 `logs\` 即可清除自己的观看进度与诊断记录。源码运行（`python main.py`）时两者写在工程根。

**重打包不会丢运行数据。** PyInstaller 会先清空 `dist\VideoFramePlayer\`，`build_exe.bat` 因此在打包前调用 `build\backup_runtime.py backup`、成功后调用 `restore`，把 `session.json*`（含 `.migrated`）和 `logs\app.log*` 暂存到项目内 `.tmp\build-backup\` 再放回。每次备份写 `manifest.json`，只恢复本次真正备份到的文件，不会把陈旧存档带回新产物；目标文件比备份更新时也不覆盖。打包失败时备份仍保留，可手动恢复：

```bash
python build/backup_runtime.py restore
```

**重打包也不会破坏 VLC 插件缓存。** 官方 `plugins.dat` 记录的是插件 DLL 的 mtime / size；PyInstaller 复制时会把 DLL 的 mtime 改成打包时刻，缓存随之失效，libvlc 启动时只能逐个 `LoadLibrary` 重建 module bank（Windows 上会触发 Defender 对「首次见到」的 DLL 做阻塞式扫描，冷启动可达几十秒）。因此 `build_exe.bat` 在 PyInstaller 成功后调用 `build\sync_plugin_cache.py`，把分发目录里每个插件 DLL 的 mtime 同步回 `vendor\vlc\plugins\` 原值，并确保 `plugins.dat` 与官方缓存字节一致。全新打包目录冷启动实测 `libvlc_new` **126.0s → 0.049s**（同一批文件，同步前后各跑一次）、真实 exe 后台初始化 0.12s，且**不删任何插件、不丢任何格式**。手动用了别的 `--distpath` 时补跑一次即可：

```bash
python build/sync_plugin_cache.py <实际分发目录>/_internal/plugins
```

> **改完源码一定要重新打包。** `dist\` 里的 exe 是上次打包时的快照，不会随源码自动更新。改了功能却仍运行旧 exe，会表现为「新功能没生效」。可用 `VideoFramePlayer.exe` 的修改时间确认是否为最新一次打包产物。

打包用哪个 Python，按以下优先级自动选择，脚本里不再写死任何本机路径：

1. 第一个命令行参数：`build_exe.bat "D:\your\env\python.exe"`
2. 环境变量：`set PYTHON_EXE=D:\your\env\python.exe`
3. 当前已激活 conda 环境：`%CONDA_PREFIX%\python.exe`
4. PATH 中的 `python`

`build_exe.spec` 同样会读取 `VLC_LIB_DIR` 决定打包时复制哪份 VLC 运行时；未设置时取 `vendor/vlc/`。

### 打包坑点

- 64 位 Python 必须配 64 位 `libvlc.dll` / `libvlccore.dll`，位数不一致直接 `WinError 193`。
- `plugins/` 必须**整体**作为目录带上；用 onedir 而非 onefile——onefile 解压到临时目录会破坏插件的相对查找路径。
- `PYTHON_VLC_LIB_PATH` 必须是 **`libvlc.dll` 的完整文件路径**（不是目录），`PYTHON_VLC_MODULE_PATH` / `VLC_PLUGIN_PATH` 必须指向 `plugins/` 目录；传反会让 python-vlc 直接 `sys.exit(1)`。
- conda 环境的 `ffi-8.dll` / `libbz2.dll` / `liblzma.dll` 放在 `Library\bin`，PyInstaller 分析不到，spec 里已显式带上（`python-vlc` 走 ctypes，`ffi-8.dll` 尤其关键）。
- `console=False` 时看不到任何异常，调试期可临时改成 `True`；`upx=False` 保持不动，UPX 压缩 Qt / VLC 的 DLL 容易损坏。

## 目录结构

```
main.py                     程序入口（日志初始化 → Qt → 后台引导引擎）
player/app_meta.py          版本号 / 窗口标题的唯一来源
player/log_setup.py         控制台 + 项目内滚动文件日志、启动现场
player/vlc_runtime.py       VLC 运行时定位与加载（必须在 import vlc 之前）
player/engine.py            后台串行 libvlc 引擎 + 50ms 状态快照 + 构造分段计时（UI 主线程零 VLC 调用）
player/frames.py            帧网格与单帧步进
player/playlist.py          递归扫描、自然排序、播放列表
player/session.py           观看记录：路径解析 / 旧存档搬迁 / 容错读写 / 后台合并写 / 原子替换
ui/session_flow.py          写盘节流 + 断点恢复状态机（纯逻辑，可脱离 Qt/VLC 单测）
ui/main_window.py           主窗口、控件、快捷键、拖拽、自动续播、VLC 后台引导与信号接线
ui/video_widget.py          原生窗口句柄 + 点击画面检测
build/build_exe.spec        PyInstaller 配置（onedir + VLC datas）
build/build_exe.bat         一键打包（运行数据备份 / 恢复 + 插件缓存修复）
build/backup_runtime.py     打包前后搬运 session.json 与 logs
build/sync_plugin_cache.py  打包后同步插件 DLL mtime，让官方 plugins.dat 命中
tests/                      单元测试（假引擎 + offscreen Qt，无需真实 VLC）
tests/e2e/e2e_session.py    真实 VLC 两进程断点验证（手工运行）
requirements.txt            pip 依赖
vendor/vlc/                 （不入库）VLC 便携运行时
```

> `dist/`、`output/`、`build/*/`、`.tmp/`、`vendor/vlc/` 均不入库，规则见 `.gitignore`。

## 界面流畅性设计

Windows 上 VLC 会把视频输出嵌成 Qt 的**原生子窗口**，vout 线程渲染 / SetParent 时会等待主线程处理窗口消息。如果主线程此刻又持有 libvlc 的 player / input 锁，两边就可能互相等待，表现为窗口「未响应」。这类死锁只在真实桌面出现，无头 / 非前台窗口环境测不出来，只能靠架构规避。

因此 `player/engine.py` 保证 **UI 主线程永不直接调用 libvlc**：

| 层 | 职责 |
| --- | --- |
| 后台 worker（唯一线程） | 串行执行全部 libvlc 调用：打开 / 停止 / 释放、播放暂停、跳转、单帧步进、倍速、音量，以及 `get_time` / `get_length` / `get_state` / `get_fps` 这些「看起来很快」的只读查询 |
| 状态快照 | worker 每 50ms 采一次状态；主线程只读加锁复制的缓存副本，状态最多滞后一个采样周期 |
| heavy 标记 | 打开 / 停止 / 释放期间 `is_busy()` 为 True，UI 跳过刷新；轻量控制不触发 busy，连点不会被吞 |
| Qt 信号 | 引擎回调与 VLC 结束事件都转成 queued signal 回主线程，绝不在回调里碰 libvlc 或控件 |

点击画面的 `WM_PARENTNOTIFY` 钩子会被 Qt 用于**每一条** Windows 消息，因此对非目标消息只做一两次整数比较就返回，不构造对象、不抛异常；40ms 轮询也只在「左键按下边沿 + 窗口激活 + 光标在画面内」时才上报。

> 连 `get_time()` 这类只读查询也放在后台是刻意的：它们同样要拿 libvlc 内部锁，真实桌面上正是它与 vout 窗口消息循环互相等待的高发点。代价是界面状态最多滞后 50ms，肉眼无感。
>
> 断点恢复的状态机已抽到 `ui/session_flow.py`：写盘节流判定、两阶段 seek、重试计数、扫描 token、用户取消都是不依赖 Qt / libvlc 的纯 Python 类，可单独单测；`MainWindow` 只按它给出的动作调用引擎与定时器。

### 启动阶段（0.3.0 起）

**这是「刚打开就未响应」的真正原因。** VLC 3.0 的 `libvlc_new()` 会同步构建完整 module bank；插件缓存失效时要逐个 `LoadLibrary` 扫描 `plugins\` 下 360 个 DLL，隔天冷启动实测 78 秒（刚打包完、文件还在系统缓存时只要 0.24 秒，所以早期没复现）。0.2.0 把这一步放在 GUI 主线程同步执行，主线程被占死，窗口自然显示「未响应」——**此时连卡顿心跳定时器都跑不起来，日志里只有一段空白**。自 0.3.1 起缓存由打包脚本修复，这一步通常只要 0.1 秒量级，详见下一节。

现在 `MainWindow.init_engine(background=True)`（`main.py` 的 GUI 入口默认）只在主线程取一次视频窗口句柄，随后把 `VlcEngine` 的整个构造丢到 `vlc-engine-boot` 后台线程：

| 阶段 | 所在线程 | 表现 |
| --- | --- | --- |
| 窗口 show / 事件循环 | GUI 主线程 | 立即可见、可拖动、可关闭，状态栏提示「正在初始化播放器」 |
| `vlc_runtime.prepare()` → `import vlc` → `libvlc_new()` → `set_hwnd()` | `vlc-engine-boot` 后台线程 | 耗时全在这里，主线程零阻塞 |
| `FrameGrid` / 回调接线 / 启动恢复 | GUI 主线程 | 通过 `_BootBridge` 的 queued signal 回主线程执行 |

等待期间主线程每 2 秒写一条 `VLC 初始化进行中：已等待 x.x s`，就绪后写 `VLC 运行时就绪 ...（后台初始化耗时 x.xx s）`；窗口在初始化完成前关掉时，后到的引擎会被直接 `release()`，不会接进已销毁的 UI。单元测试 / e2e 脚本用 `init_engine(background=False)` 保持同步语义，便于断言。

### 插件缓存（0.3.1 起）

`vendor/vlc/plugins/plugins.dat`（309KB）是官方 VLC 便携包自带的 module bank 缓存，每个条目都与同目录 DLL 的 mtime / size 绑定。PyInstaller 复制 `plugins\` 时会重写所有 DLL 的 mtime，缓存却字节不变 → libvlc 启动时打出 360 条 `stale plugins cache: modified ...`，缓存 100% 失效 → 全量 `LoadLibrary` → Windows Defender 对每个「首次见到」的 DLL 做阻塞式实时扫描。这才是冷启动几十秒的真正触发条件（不是某个重插件，也不是 CPU）。

`build/sync_plugin_cache.py` 在打包后把 mtime 同步回源值并校验缓存文件，让 `CacheLoad` 直接命中。本机实测：全新打包目录 `stale` 报错 360 → 0、`libvlc_new` 冷态 **126.0s → 0.049s**（热态 0.315s → 0.046s）、真实 exe 后台初始化 **0.12s**、真实 WAV 播放 2401ms 零错误（缓存命中不会丢解码器）。缓存生效时 VLC 只在真正用到某模块时才加载它，所以格式支持一个不少。

排查缓存是否生效，可用 `--verbose=2` 建一次实例看有没有 `stale plugins cache`：

```bash
python .tmp/diag/probe_plugin_cache.py <分发目录>/_internal <分发目录>/_internal/plugins 2> vlc.log
grep -ci "stale plugins cache" vlc.log
```

> 探针在 `.tmp/`、不入库。`vlc-cache-gen.exe` 直接对打包目录运行只会生成 24 字节空缓存，不能替代 mtime 同步；删掉 `plugins.dat` 则必定走全量扫描。

## 日志与排障

打包 exe 是 `console=False` 的 GUI 程序，`stderr` 没有控制台可去。因此 `main.py` 在构造 Qt / VLC 之前先装日志：控制台 INFO、文件 DEBUG，UTF-8，2MB × 3 份滚动。

| 形态 | 日志路径 |
| --- | --- |
| 源码运行 | `<工程根>\logs\app.log` |
| 打包 exe | `<exe 所在分发文件夹>\logs\app.log` |
| `VFP_DATA_DIR` 覆盖 | `<VFP_DATA_DIR>\logs\app.log` |

启动会写一份现场：版本号、Python 版本、系统、是否冻结态、数据根、日志 / 存档路径及关键环境变量；引擎就绪后记录 VLC 运行时目录，退出再写一条分隔线，方便按会话切分。

**VLC 构造分段耗时**：引擎构造完写一条 `VLC 引擎构造耗时 [线程名]: 定位/加载 … | import vlc … | libvlc_new … | media_player_new … | set_hwnd … | 合计 …`。哪一段慢一目了然——若 `libvlc_new` 异常偏大，多半是插件缓存失效导致冷启动磁盘 / 杀软扫描 360 个插件 DLL（见「插件缓存」一节）。后台等待期间还有每 2 秒一条 `VLC 初始化进行中`，所以启动再慢也不会出现「日志一片空白、不知道卡在哪」。

**UI 卡顿心跳**：200ms 刷新定时器在每一拍开头检查距上次刷新的间隔，超过 2 秒就写一条 `UI 主线程疑似卡顿` 的 WARNING 并带上停顿毫秒数。即使没开外部诊断工具，卡过一次也会留下证据（系统休眠 / 断点调试也可能触发，看时间戳即可分辨）。注意：如果主线程被彻底占死，这一拍要等恢复后才写得出，所以「启动日志后面长时间空白」本身也是同步阻塞的线索。

遇到「未响应」时：

1. 先看窗口标题的版本号；**0.2.0 及更早**的启动阶段卡顿是已知问题，换 0.3.1+ 的构建即可；若新版仍慢，按「插件缓存」一节检查 stale 报错；
2. 别强杀，等 2–3 秒让它自己恢复，打开上表的 `app.log`，找 `VLC 引擎构造耗时`（启动慢）与 `UI 主线程疑似卡顿`（运行中卡），连同前后 WARNING / ERROR 记下时间点；
3. 需要线程级堆栈时，用本机 `.tmp/diag/watch_freeze.py` 配合 `.tmp/tools/pyspy/py-spy.exe` 在卡住时 attach 打包 exe，把 dump 结果一起留档（这两个是本机诊断工具，位于 `.tmp/`，不入库）；
4. 重打包时日志由 `build_exe.bat` 自动备份，不会因 PyInstaller 清空目录而丢失。

> 日志只写本地，无任何网络上报；目录不可写 / 文件损坏时退回纯控制台，绝不影响启动。

## 观看记录 / 断点续播

关掉软件后，下次打开会自动回到上次的视频和播放位置，不用重新找。

- **记录内容**：当前文件夹（递归播放列表）、正在播放的视频、播放位置、倍速、音量、静音状态，以及退出时是否正在播放。
- **恢复行为**：启动后自动重建播放列表、定位到上次那一集并跳到断点。退出时正在播放 → 恢复后继续播放；退出时是暂停 → 恢复后停在断点，按空格或点击画面继续。状态栏会提示「已恢复上次观看」。
- **失效容错**：视频被移动/删除、文件夹不可读、记录损坏或版本不符，都只是跳过恢复，不弹框、不影响启动。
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
| 异步写盘 | 播放期间的状态写入全在后台 daemon 线程，主线程只投递快照，磁盘 I/O 为零 |
| 5 秒节流 + 合并 | 每 5 秒最多写一次；位置变化不足 1 秒且无其它改动就跳过；连续快照只保留最新一份 |
| 原子替换 + 序号 | 临时文件 + `os.replace`，崩溃不留半个 JSON；带单调序号，退出时的最终快照不会被后台旧快照覆盖 |
| 延迟恢复 | 窗口显示、引擎就绪后再读记录（延迟 400ms），首帧不读盘、不扫目录 |
| 后台重建列表 | 恢复时的文件夹递归遍历在后台线程，结果经 Qt 信号回主线程，几百个视频也不冻结界面 |
| 两阶段 seek 校验 | VLC 刚起播时 `set_time()` 会「乐观」成功、随后又把位置冲回 0。因此提交 seek 后**隔一拍再校验**，未落地就重新提交（最多 3 秒），确认后才提示恢复完成 |
| 恢复期不覆盖存档 | 断点未确认落地前不写盘，避免恢复异常时把上次的真实进度覆盖成 0 |
| 退出不等待 | 关窗时同步写一次最终快照（<1ms），不等后台队列 |

> 记录的是「上次会话」，不是每个视频各自的历史进度：逐帧分析时重新打开某一集通常是想从头看，自动跳转反而会干扰。

## 回归测试

```bash
conda activate video-player
python -m unittest discover -s tests -v
```

全部 **150 个单元测试**在 offscreen Qt 平台下运行，约 4 秒，不需要真实 VLC、视频文件或网络。

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_session.py` | 假引擎跑完整恢复链路：存档容错、异步合并写、退出竞态、文件夹 / 单文件恢复、片尾断点、用户打断恢复；数据根（源码态 / 冻结态 / `VFP_DATA_DIR`）与旧存档搬迁 |
| `tests/test_video_click.py` | 点击画面三条检测通道、去重、按住不放 / 窗口失焦 / 光标在控制栏、主窗口接线 |
| `tests/test_session_flow.py` | 写盘节流判定、两阶段 seek 状态机、片尾断点、取消 / 中止 / 重试耗尽 |
| `tests/test_engine.py` | 假 `vlc` 模块验证后台串行队列、heavy / light busy 标记、状态快照、结束事件、异常回调、release 后拒收任务 |
| `tests/test_playlist.py` | 自然排序、多层目录分组、递归 / 非递归扫描、隐藏目录裁剪、不可读目录容错、播放列表边界 |
| `tests/test_frames.py` | fps 校准、帧网格 seek、**seek 失败不误减帧序号** |
| `tests/test_vlc_runtime.py` | 查找优先级、DLL 完整路径 / plugins 目录环境变量、插件缺失与加载失败的可读报错 |
| `tests/test_app_support.py` | 版本号标题、文件日志幂等 / 滚动 / 不可写降级、启动现场 |
| `tests/test_build_backup.py` | 模拟 PyInstaller 清空分发目录后的备份 / 恢复、陈旧存档不回放、不覆盖更新目标 |
| `tests/test_sync_plugin_cache.py` | 模拟 PyInstaller 改掉 DLL mtime 后的缓存修复：时间戳同步、缓存字节一致、幂等、内容不变、缺失容错 |
| `tests/test_engine_boot.py` | VLC 在后台线程构造、`init_engine()` 立即返回不阻塞 GUI、成功 / 失败信号接线、等待进度日志、关窗竞态释放后到引擎、同步模式兼容 |

### 真实 VLC 端到端

`tests/e2e/e2e_session.py` 是**手工脚本**（文件名不以 `test_` 开头，不会被 discover 收集）：两个独立进程分别负责保存与恢复，模拟「今天关掉、明天打开」。测试用的 14 秒 WAV 由标准库即时生成到 `.tmp/e2e/data`，不入库二进制；`VFP_DATA_DIR` 与 `APPDATA` 都被隔离，绝不碰真实旧存档。脚本用 `init_engine(background=False)` 同步初始化真实 VLC 便于顺序断言，GUI 入口才走后台引导。

```bash
conda activate video-player
python tests/e2e/e2e_session.py save      # 期望 SAVE_OK = True
python tests/e2e/e2e_session.py restore   # 期望 RESUME_OK = True
```

可用 `VFP_DATA_DIR` 指定两轮共享的数据根。恢复成功的判据：全新进程里播放位置回到约 8 秒、状态栏出现「已恢复上次观看」。
