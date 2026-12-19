# DeskMemory iPhone 内测指南

**先同步一次，再带手机出门。** 电脑睡眠或关机后，iPhone 开飞行模式也能搜到已保存的记录。手机首页显示副本的生成时间。后续改动要等下次同步后才可见。

![iPhone 模拟器中的 DeskMemory，使用应用内示例数据](iphone-preview.png)

## 今天先跑起来

### 1. 在 Mac 上预览或安装到 iPhone

下载 [DeskMemory-feature-ios-companion.zip](https://github.com/ronzma17/DeskMemory/archive/refs/heads/feature/ios-companion.zip) 并解压。项目要求 Xcode 16 或更高版本和 iOS 17 或更高版本。推荐使用与手机系统兼容的新版 Xcode。没有账号也能运行演示模式。

- **先看界面**。在 Mac 上打开 Xcode 并安装一个 iPhone 模拟器，在项目目录运行 `bash ios/Preview.command`。点「体验演示数据」，搜索 `87.40` 看电费账单，或试试聊天、时间线和问 AI。演示问答使用固定样例，不调用模型，不消耗点数。真实同步和秒传请用下方真机路径。
- **安装到自己的 iPhone**。在 Xcode 的 Settings → Accounts 登录自己的 Apple 账号。打开 `ios/DeskMemory.xcodeproj`，选择 DeskMemory 应用目标，在 Signing & Capabilities 开启自动签名并选择自己的 Team。若标识已被占用，改为自己的唯一 Bundle Identifier。用线连接并信任这台 Mac，在手机「设置 → 隐私与安全性」按系统提示开启开发者模式。选择这部 iPhone 为运行目标，按 ⌘R。应用启动后可拔线。
- [Apple 的真机运行说明](https://developer.apple.com/documentation/xcode/running-your-app-in-simulator-or-on-a-device) 和 [开发者模式说明](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device) 有签名及设置步骤。模拟器应用只能在 Mac 模拟器运行。本分支未上传 TestFlight。

已有 `~/DeskMemory` 源码时，也可在终端新建独立目录。下面的命令只需首次执行，不切换现有目录的分支。

```bash
git -C "$HOME/DeskMemory" fetch origin feature/ios-companion
git -C "$HOME/DeskMemory" worktree add --detach "$HOME/DeskMemory-iPhone" FETCH_HEAD
cd "$HOME/DeskMemory-iPhone"
open ios/DeskMemory.xcodeproj
```

### 2. 启动带 iPhone 设置的电脑测试版

先从托盘退出原版，避免同时运行两份程序。测试版默认使用同一系统用户原有的 DeskMemory 数据目录。先用无敏感信息的测试资料，手机端仅提供只读记录和独立文件收发。

| 平台 | 启动方式 |
| --- | --- |
| Windows | 下载 [DeskMemory-iPhone-Desktop-Windows.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50467026907/artifacts/17300469490)，完整解压，运行其中的 `DeskMemory.exe`。保留旁边的依赖文件。 |
| Apple 芯片 Mac | 下载 [DeskMemory-iPhone-Desktop-macOS.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50467026907/artifacts/17301681495)，解压内层 `*-arm64-local.zip`。这是本机测试签名版，未经 Apple 公证。系统限制打开时可从源码启动。 |
| 已有 Mac 开发环境 | 在上面新建的 `~/DeskMemory-iPhone` 目录执行 `"$HOME/DeskMemory/.venv/bin/python" -m deskmemory tray`，复用已装好依赖的虚拟环境。 |

以上桌面包来自 [GitHub Actions 的电脑端构建](https://github.com/ronzma17/DeskMemory/actions/runs/50467026907)。下载需登录 GitHub，构建包保留 7 天。过期后可按 [README](../README.md) 在本分支构建。不要覆盖原有安装目录。测试后退出预览版即可换回原版。

### 3. 一次配对，离线使用

1. 在电脑打开 **设置 → 通用 → iPhone → 管理连接 → 离线同步**。需要剪贴板时先开启电脑端剪贴板历史，确认未暂停。
2. 首选两端可见的私人 iCloud 云盘目录。也可以选择电脑已经同步到本地且 iPhone「文件」能访问的其他云盘目录，例如 Google Drive。选择**上级文件夹**，点「开始同步」。DeskMemory 在里面创建 `DeskMemory Sync`。每台电脑使用不同的上级文件夹。
3. 等 iPhone 的「文件」能看到该目录中的 `DeskMemory.dmsnap`，用 **DeskMemory 应用** 扫描电脑上的二维码，点「选择同步文件夹」，选中 **DeskMemory Sync**。扫码只传递解密密钥。云盘负责传递加密记录。无需同一 Wi-Fi、端口转发或 Tailscale。
4. 确认手机搜索页顶部有「离线副本」和生成时间。下拉可检查更新。若云盘不允许选择文件夹，先在「文件」里下载 `DeskMemory.dmsnap`，扫码后点「仅导入单个文件」。此方式适合一次性查阅，后续更新可能需要重新导入，秒传需要文件夹权限。
5. **验收离线**。搜一条确实同步过的标题或编号。让电脑休眠，打开 iPhone 飞行模式，彻底退出再重新打开应用。用 Face ID 或设备密码解锁，搜索同一编号并进入详情。切到时间线、聊天、待办和剪贴板检查旧记录是否可读。若之前选过实时连接，可在齿轮菜单切回「使用离线副本」。

## 在外面能做什么

| 功能 | 电脑关机、手机断网 | 联网后 |
| --- | --- | --- |
| 搜索、时间线、聊天、待办、剪贴板 | 搜已同步的标题、应用、文字、聊天内容，按天浏览，查看已存的预览 | 手机从同步目录读取已发布的新版。只有电脑再次工作时才能导出新记录 |
| 本机问答 | 支持本机模型的设备可用已保存记录回答。模型不可用时「相关记录」按关键词、日期和类型查找原文 | 不自动向外部模型发送内容 |
| 文件记录 | 查看名称、时间和可用的摘要 | 原文件需要先放进秒传目录 |
| 秒传 | 已下载文件取决于「文件」的离线可用性 | 云盘把文件送到另一端，电脑离线时要等它重新联网才会收取 |
| 电脑端 AI、更多历史与可用大图 | 只可查看此前同步的内容 | 可选实时连接需要电脑唤醒并运行 DeskMemory |

**离线范围**。总计最多 3,000 条，包括 1,800 条屏幕文字、500 条浏览记录、400 条文件记录、聊天、待办和剪贴板各 100 条。最多含 40 张截图预览、8 张剪贴板图片预览。时间线依据屏幕记录，按手机本地日期显示。长文本和长对话会截短，容量上限、隐私过滤和保留策略可能进一步减少数量。手机不会读取系统剪贴板。点「复制」仅复制所选内容到本机，五分钟后过期。

**刷新与性能**。电脑端默认关闭。开启后由后台线程约每 15 分钟检查一次，忙碌、锁定或正在处理维护任务时跳过自动更新。无变化时跳过重复写入。手动点「立即同步」可提前导出。iPhone 启动先读本地副本，前台会尝试刷新并约每三分钟检查一次。网络中断、文件损坏或旧版本回流时保留上次通过校验的副本。搜索和新副本处理在后台执行，列表每页 24 条，预览按需加载。同步不读取或改写原有 Google Drive 备份，也不会把整份数据库或电脑主密钥交给手机。

**问答**。本机问答需要用 Xcode 26 或以上构建，且 iPhone 上的 Apple 系统语言模型可用。每次提问只从本地取最多五条相关记录的片段。没有匹配就提示重新搜索。生成内容可能有误，点来源核对原文。使用「实时连接 · 问 AI」时沿用电脑端的 AI 权限，单次提问需要确认，相关文字脱敏后可能发给设置的服务商并消耗点数，不追加桌面聊天。

## 秒传和可选的实时连接

- **电脑发手机**。把文件放入 `DeskMemory Sync/To iPhone`，等云盘同步后在 iPhone「秒传」下拉刷新，点文件下载，在分享面板选择「存储到文件」或其他应用。
- **手机发电脑**。在「秒传」选择文件、照片或视频，电脑端查看 `DeskMemory Sync/From iPhone`。单文件上限 512 MiB，支持进度、取消和同名自动编号。上传完成表示已写入所选目录，送达速度取决于网络和云盘。两个目录必须存在，若云盘忽略空文件夹，可手动建回同名目录。
- **实时访问**。两端登录同一 Tailscale 网络并保持联网，在电脑「实时连接 · 问 AI」按需要开启 AI，显示二维码，三分钟内用手机配对。手机可以走蜂窝网络。实时配对最多七天，仅一部手机。电脑锁定、退出或撤销后，可能需要重新扫码。实时传输使用用户目录的 `DeskMemory Drop`，内部也有 `To iPhone` 和 `From iPhone`。此模式与离线副本分开，不会自动创建离线副本。

## 隐私和清理

- 同步记录使用独立随机密钥和 AES-GCM 加密。密钥保存在手机本机钥匙串。**不要转发离线二维码**。能同时获得二维码和副本的人可以读取记录。
- **秒传目录中的原文件没有额外的 DeskMemory 加密**，有目录权限的人可以读取。请选择私人云盘并按需清理原件。
- 电脑删除的记录会在下一次成功导出和手机刷新后从当前副本消失。停止同步、退出登录或断开连接不会远程擦除旧副本。需要清除时，电脑点「停止同步」，iPhone 齿轮菜单点「移除离线副本」，并按需清理云盘上的副本、历史版本与收发文件。实时访问需另行断开。
- 手机长期离线时，电脑无法撤回它已有的内容。不要把含隐私记录的手机交给不受信任的人。

## 可复现测试

Mac 在仓库根目录运行 `bash ios/Test.command`。脚本新建临时 iPhone 模拟器，执行单元和界面测试，保留结果到 `ios/build/reports`，仅清理自己创建的模拟器。运行 `python tools/benchmark_phone.py --writer --rounds 5` 可使用生成数据测导出及并发写入。真机网络、云盘文件夹授权、后台传输及真实模型质量需要另行实测。

### 本次内测结果

- [iPhone 测试报告与模拟器下载](https://github.com/ronzma17/DeskMemory/actions/runs/50468383137) 对应提交 `d4f6e87`。Xcode 16.4 和 26.3 均完成 iPhone Release 未签名编译，各通过 20 项单元测试和 4 项界面测试。需要预编译模拟器应用时，可下载 [DeskMemory-iPhone-Simulator-Xcode-26.3.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50468383137/artifacts/17302710353)，解压内层 `DeskMemory-Simulator.zip` 后将 `DeskMemory.app` 拖到 Mac 上已启动的兼容模拟器。
- 用 3,000 条合成记录反复执行命中末条和无匹配查询，共 20 次。Xcode 16.4、26.3 模拟器建索引分别为 86 和 81 毫秒，查询中位耗时 2.98 和 3.94 毫秒，第 95 百分位为 4.71 和 8.30 毫秒。计时只覆盖内存检索，不含解密、界面渲染和模型推理。

- 在 [Windows 和 Mac 构建任务](https://github.com/ronzma17/DeskMemory/actions/runs/50467026907) 中，两个平台各通过 81 项测试，另校验了打包后的启动命令。桌面端完整 Linux 回归通过 1,445 项，跳过 12 项依赖 Windows 的测试，另有 3 条依赖弃用警告。
- Linux 合成负载含 10,001 条屏幕记录和 700,002 条 OCR 索引关联。七轮测试中，生成 3,000 条记录及 48 张预览的加密副本中位耗时 1.61 秒，副本约 0.71 MB。并发数据库写入的第 95 百分位耗时从 1.23 毫秒上升到 3.01 毫秒，最长 19.49 毫秒。这些数字不含录屏、OCR 处理和云盘传输，无法据此判断所有电脑上的帧率和耗电。
- 模拟器使用电脑端格式的合成副本测试。重新打开时源文件夹已不存在，仍可查中文和聊天。还测试了错误密钥、损坏数据、旧版回流、移除剪贴板条目、重开后双向传输、同名保护与中英文界面。传输校验使用本地测试目录。
- **待真机验证**。扫码、Face ID、iCloud 或其他文件提供商授权、跨蜂窝网络实时连接、本机模型生成、外部 AI 服务及低电量下的体验。外部服务测试使用模拟响应，没有发送个人记录或产生费用。
