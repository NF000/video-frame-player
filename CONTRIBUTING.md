# 贡献指南

先说清楚边界：这是 **Windows 64 位桌面程序**，播放内核是 LGPL 版 libmpv。仓库里没有 DLL，
clone 下来只能跑测试，不能直接播视频——这是刻意的，第三方二进制不入库。

## 开发环境

- Windows 64 位 + Python 3.12（推荐 conda；路径里有空格也支持）
- 唯一 pip 依赖来源是 `pyproject.toml`，`requirements.txt` 只是转发
- `player/_vendor/mpv.py` 是随项目分发的 python-mpv 单文件绑定，**不走 pip**
- 运行需要 `libmpv-2.dll`（64 位、LGPL 构建）：

```bash
conda create -n video-player python=3.12 -y
conda activate video-player
python -m pip install -r requirements.txt

# 把 DLL 放到 vendor/mpv/，或用环境变量指定它所在目录
set VFP_MPV_LIB_DIR=D:\path\to\lgpl\libmpv\dir
python main.py
```

Python 与 DLL 位数必须一致，否则加载时报 `WinError 193`。不要用 GPL 构建的 DLL，
那会引入源码披露义务；上游地址见 README「许可证」章节。

## 测试

单元测试不依赖真实 DLL、视频文件或显示器——引擎是假替身、Qt 跑 offscreen、媒体文件
用临时目录里的假数据。所以改动后本地跑一遍是基本要求：

```bash
set QT_QPA_PLATFORM=offscreen
python -m unittest discover -s tests
```

当前 **189 个测试**，约 5 秒。CI 在 push / PR 时跑同一套（Windows + Python 3.12），
另有独立 job 守打包脚本。

真实引擎的端到端验证是手工脚本，不会被 discover 收集，需要真实 libmpv 和音频设备：

```bash
python tests/e2e/e2e_session.py save      # 期望 SAVE_OK = True
python tests/e2e/e2e_session.py restore   # 期望 RESUME_OK = True
```

`VFP_DATA_DIR` 可指定两轮共享的数据根；脚本会隔离 `APPDATA`，不会碰你真实的观看记录。

## 几条不能踩的线

1. **运行期 UI 主线程不碰 mpv。** 全部属性读写和播控在唯一 worker 串行执行，
   主线程只读 50ms 状态快照。唯一例外是启动时同步构造一次 MPV 实例。
   新增引擎调用前先看 `player/mpv_engine.py` 的队列约定。
2. **符号 `VlcEngine` 必须保留。** 它现在指向 mpv 引擎工厂，20 多处测试 patch 依赖这个名字；
   改名会让测试网整个失效。
3. **运行数据不出项目目录。** 源码态写工程根，冻结态写 exe 所在分发文件夹。
   禁止把 `session.json`、`logs/`、临时产物写到 `%APPDATA%` / `%TEMP%` / `Path.home()`。
4. **版本号只有一个来源**：`player/app_meta.py` 的 `__version__`。窗口标题、启动日志、
   打包日志都引用它，别在别处硬编码。
5. **DLL 身份绑定不能绕。** `player/mpv_runtime.py` 校验后的绝对路径写入
   `VFP_MPV_DLL_PATH`，vendored 加载器优先且仅用它。不要改回按名字在 `PATH` 上找——
   同名 DLL 混淆会让校验形同虚设。

## 打包 exe

用 onedir，整包分发（单个 exe 找不到 DLL）。PyInstaller 的 `COLLECT` 会先清空分发目录，
而冻结态的数据根恰好就是它——所以必须走「备份 → 构建 → 恢复」三步：

一键入口：`build\build_exe.bat`（cmd）或 `.\build\build_exe.ps1`（PowerShell，可传 Python 路径作第一个参数）。
**先激活环境再打包**（conda / uv 都行）。两台脚本只认当前激活的环境，顺序是：
命令行参数（一次性覆盖）→ `%CONDA_PREFIX%`（conda）→ `%VIRTUAL_ENV%`（venv / uv）→ PATH。
刻意**不设全局 `PYTHON_EXE`、也不建项目内 Python 路径文件**：Python 来源只有一个，
换环境只需重新激活，不会影响其他项目，排查时也不会有「到底用的哪个 Python」的歧义。

手动三步（PowerShell）：

```powershell
$py = "python"   # 或 "D:\software\miniconda3\envs\video-player\python.exe"
# 先 cd 到项目根目录（如 Set-Location "D:\project\windows-project\video-frame-player"）
$env:PYTHONPATH = $null
& $py build\backup_runtime.py backup
& $py -m PyInstaller --noconfirm --distpath dist --workpath output build\build_exe.spec
& $py build\backup_runtime.py restore
```

`$env:PYTHONPATH = $null` 必须保留（Git Bash 下等价写法是 `env -u PYTHONPATH`），
否则 PyInstaller 清理 `dist` 时会被安全钩子拦下。产物在 `dist/VideoFramePlayer/`，
目录名由 `build/build_const.py` 的 `OUTPUT_NAME` 决定，不含版本后缀。

打包层有两处刻意设计，改 spec 时别踩：

- `excludes` 只挡 Python 模块，**挡不住 PySide6 hook 收集的 Qt 二进制家族**。
  瘦身过滤写在 `Analysis` 之后，直接删 `a.binaries` / `a.datas`。
- `licenses/` 下的 LGPL/GPL 全文会被复制进 `_internal/licenses/`，缺文件会让构建中止。
  这是 LGPL 分发的硬要求，不要为了省 48KB 去掉。

打包后至少做一次 offscreen 冒烟启动，确认引擎构造耗时正常、日志无 DLL 缺失报错。

## 改代码也要改文档

- 实现与需求书不一致时，**反向更新需求书对应条款**，不要只改代码；
- 取舍方案在 README 里留一条决策记录（编号、原规格、采用方案、理由与验证依据）；
- 体积、行数、路径这类数字改完务必实测回写——文档里的过时数字比没有更误导人。

## 提交与 PR

- 一事一提交，标题用 Conventional Commits（`fix:` / `feat:` / `docs:` / `build:` / `test:`）。
- 只提交源码、构建必需清单和工程文档。构建产物、缓存、日志、`.workbuddy/`、密钥
  一律由 `.gitignore` 排除；提交前用 `git status --ignored` 复核。
- PR 描述写清楚「改了什么、为什么、怎么验证的」，并确认 CI 两个 job 全绿。
- 涉及播放内核、存档状态机、窗口消息钩子的改动，请在描述里说明验证方式（单测 / e2e / 冒烟）。
