# DeskMemory iPhone 内测指南

**日常收发都在 DeskMemory 里完成。** 首次配对后，把文件拖进电脑端窗口，松到「发到 iPhone」上。手机打开「秒传」就能看到文件，轻点预览，长按复制、分享或保存。手机回传时，电脑会自动把文件放进接收文件夹。

**当前测试包的限制**。内置 Google Drive 代码已接入。仓库没有对应的 iOS OAuth 客户端 ID，预编译模拟器包未启用 Google 授权。普通用户使用配置完成的版本时只需在两端授权同一 Google 账号，无需下载 Google Drive 或 Tailscale，无需同一 Wi-Fi。开发者配置见下文。当前用演示模式可测试长按操作，用 Mac 和 iPhone 自带的 iCloud 云盘可测试双向收发。

**出门前先同步一次。** 电脑睡眠或关机后，iPhone 开飞行模式也能搜到已保存的记录。手机首页显示副本的生成时间。后续改动要等下次同步后才可见。

![iPhone 模拟器中的 DeskMemory，使用应用内示例数据](iphone-preview.png)

## 今天先跑起来

### 1. 在 Mac 上预览或安装到 iPhone

下载 [DeskMemory-feature-ios-companion.zip](https://github.com/ronzma17/DeskMemory/archive/refs/heads/feature/ios-companion.zip) 并解压。项目要求 Xcode 16 或更高版本和 iOS 17 或更高版本。推荐使用与手机系统兼容的新版 Xcode。没有账号也能运行演示模式。

- **先看界面**。在 Mac 上打开 Xcode 并安装一个 iPhone 模拟器，在项目目录运行 `bash ios/Preview.command`。点「体验演示数据」，搜索 `87.40` 看电费账单，或试试聊天、时间线和问 AI。打开「秒传」，长按示例图片或文本文件，检查复制、分享和存储操作。演示问答使用固定样例，不调用模型，不消耗点数。真实同步和秒传请用下方真机路径。
- **安装到自己的 iPhone**。在 Xcode 的 Settings → Accounts 登录自己的 Apple 账号。打开 `ios/DeskMemory.xcodeproj`，选择 DeskMemory 应用目标，在 Signing & Capabilities 开启自动签名并选择自己的 Team。若标识已被占用，改为自己的唯一 Bundle Identifier。用线连接并信任这台 Mac，在手机「设置 → 隐私与安全性」按系统提示开启开发者模式。选择这部 iPhone 为运行目标，按 ⌘R。应用启动后可拔线。
- [Apple 的真机运行说明](https://developer.apple.com/documentation/xcode/running-your-app-in-simulator-or-on-a-device) 和 [开发者模式说明](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device) 有签名及设置步骤。模拟器应用只能在 Mac 模拟器运行。本分支未上传 TestFlight。

已有 `~/DeskMemory` 源码时，也可在终端新建独立目录。下面的命令只需首次执行，不切换现有目录的分支。

```bash
git -C "$HOME/DeskMemory" fetch origin feature/ios-companion
git -C "$HOME/DeskMemory" worktree add --detach "$HOME/DeskMemory-iPhone" FETCH_HEAD
cd "$HOME/DeskMemory-iPhone"
open ios/DeskMemory.xcodeproj
```

之前建过上述测试目录时，只更新这个目录。下列命令会在本地有冲突时停止，保留现有改动。更新后再做下面的 iOS 配置。

```bash
git -C "$HOME/DeskMemory-iPhone" fetch origin feature/ios-companion
git -C "$HOME/DeskMemory-iPhone" merge --ff-only FETCH_HEAD
```

也可直接下载 [DeskMemory-iPhone-Simulator-Xcode-26.3.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50512573741/artifacts/17319976502) 或 [DeskMemory-iPhone-Simulator-Xcode-16.4.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50512573741/artifacts/17320290122)。解压其中的 `DeskMemory-Simulator.zip`，把 `DeskMemory.app` 拖入 Mac 上已启动的兼容 iPhone 模拟器。模拟器预览包仅支持在 Mac 预览。

### 2. 启动带 iPhone 设置的电脑测试版

先从托盘退出原版，避免同时运行两份程序。测试版默认使用同一系统用户原有的 DeskMemory 数据目录。先用无敏感信息的测试资料，手机端仅提供只读记录和独立文件收发。

| 平台 | 启动方式 |
| --- | --- |
| Windows | 下载 [DeskMemory-iPhone-Desktop-Windows.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50513221198/artifacts/17320120976)，完整解压，运行其中的 `DeskMemory.exe`。保留旁边的依赖文件。 |
| Apple 芯片 Mac | 下载 [DeskMemory-iPhone-Desktop-macOS.zip](https://github.com/ronzma17/DeskMemory/actions/runs/50513221198/artifacts/17319483514)，解压内层 `*-arm64-local.zip`。这是本机测试签名版，未经 Apple 公证。系统限制打开时可从源码启动。 |
| 已有 Mac 开发环境 | 在上面新建的 `~/DeskMemory-iPhone` 目录执行 `"$HOME/DeskMemory/.venv/bin/python" -m deskmemory tray`，复用已装好依赖的虚拟环境。 |

以上桌面包来自 [GitHub Actions 的电脑端构建](https://github.com/ronzma17/DeskMemory/actions/runs/50513221198)。下载需登录 GitHub，构建包保留 7 天。过期后可按 [README](../README.md) 在本分支构建。不要覆盖原有安装目录。测试后退出预览版即可换回原版。

### 3. 首次连接

#### 内置 Google Drive

**只需开发者在发布前配置一次。** 在桌面端登录所用的同一个 [Google Cloud 项目](https://console.cloud.google.com/auth/clients) 中启用 Drive API，创建类型为 iOS 的 OAuth 客户端。Bundle ID 必须和签名目标一致，工程默认值为 `com.mydeskmemory.companion`。若应用处于 Google 测试状态，把测试账号列入许可名单。

从 Google 下载 iOS 客户端的 plist，在仓库根目录运行下面的命令，将路径替换为实际文件路径。脚本只读取本地配置，检查 Bundle ID，并将公开的客户端 ID 写入工程的两个构建配置。重新打开工程后选真机运行。

```bash
python3 tools/configure_iphone_google.py "$HOME/Downloads/GoogleService-Info.plist"
open ios/DeskMemory.xcodeproj
```

也可以把完整的 iOS OAuth 客户端 ID 作为脚本参数，或手动在 Xcode 的 DeskMemory 应用目标 → Build Settings 搜索 `DESKMEMORY_GOOGLE_IOS_ID`，将 Debug 和 Release 的占位值改成该客户端 ID 去掉 `.apps.googleusercontent.com` 后缀的部分，重新构建。工程会生成回调 URL Scheme。只用公开的 iOS 客户端 ID，勿填入桌面端 ID、客户端密钥或令牌。参见 [Google iOS 凭据说明](https://developers.google.com/identity/sign-in/ios/start-integrating) 和 [Drive 应用数据目录](https://developers.google.com/workspace/drive/api/guides/appdata)。

**已配置版本的用户操作**

1. 电脑打开「设置 → 通用 → iPhone → 管理连接 → 离线同步」。若尚未授权，按提示在「设置 → 备份与恢复」授权 Google Drive。授权范围为 DeskMemory 的专用应用数据目录。同步不会从原有备份还原整个数据库。
2. 点「使用 Google Drive 同步」，等首份加密副本上传完成。用手机上的 DeskMemory 扫电脑二维码，在系统授权页选择电脑备份使用的 Google 账号。两端独立保存授权。扫码只用来配对，之后无需每次扫码。
3. 确认 iPhone 搜索页显示离线副本时间。需要剪贴板时先启用电脑端的剪贴板历史，确保未暂停，点「立即同步」再在手机下拉刷新。

**更换账号或重新授权前**，先等电脑队列清空。为避免发错账号，电脑更换授权后会停用原有队列，即使重新授权同一账号也可能需要重新配对。若提示同步失败，保留待发原件，停止同步后重新开启并扫码。停止会清除未上传的临时副本。

#### 现有测试包可用的云盘文件夹模式

1. 在「设置 → 通用 → iPhone → 管理连接 → 离线同步」选择两端可见的私人云盘上级文件夹，点「开始同步」。DeskMemory 会创建 `DeskMemory Sync`。各台电脑请选择不同的上级文件夹。
2. Mac 与 iPhone 可用同一 Apple 账号的 iCloud 云盘，两端都须开启同步。Windows 使用此模式需要可同步到本地的云盘客户端。云盘的文件提供商须允许 iPhone「文件」访问文件夹。
3. 初次配对时，等「文件」能看到 `DeskMemory Sync/DeskMemory.dmsnap`，用手机上的 DeskMemory 扫码，点「选择同步文件夹」并选中 `DeskMemory Sync`。之后可直接在 App 内收发。若提供商只允许选择单个文件，可导入 `DeskMemory.dmsnap` 做离线查询，但无法自动更新或收发文件。
4. 此模式的秒传文件由云盘本身保护。请只用私人目录和非敏感测试文件。收件在 `DeskMemory Sync/From iPhone`，发件在 `DeskMemory Sync/To iPhone`。若提供商没有同步空目录，请先确认两者都可见。

#### 验收离线

在手机查一条已同步的编号，让电脑休眠，再让手机开飞行模式，退出后重开 DeskMemory。用 Face ID 或设备密码解锁，再查同一编号并打开详情。检查时间线、聊天、待办和剪贴板。若之前选过实时连接，可在齿轮菜单切回「使用离线副本」。

## 在外面能做什么

| 功能 | 电脑关机、手机断网 | 联网后 |
| --- | --- | --- |
| 搜索、时间线、聊天、待办、剪贴板 | 搜已同步的标题、应用、文字、聊天内容，按天浏览，查看已存的预览 | 手机读取电脑已发布的新版。只有电脑再次工作时才能导出新记录 |
| 本机问答 | 支持本机模型的设备可用已保存记录回答。模型不可用时「相关记录」按关键词、日期和类型查找原文 | 不自动向外部模型发送内容 |
| 文件记录 | 查看名称、时间和可用的摘要 | 原文件需在电脑端单独拖到「发到 iPhone」 |
| 秒传 | 需要长期离线保存时长按，存到「我的 iPhone」 | 手机可获取上传完成的文件。电脑离线时，手机已上传的文件等电脑恢复后自动收取 |
| 电脑端 AI、更多历史与可用大图 | 只可查看此前同步的内容 | 可选实时连接需要电脑唤醒并运行 DeskMemory |

**离线范围**。总计最多 3,000 条，包括 1,800 条屏幕文字、500 条浏览记录、400 条文件记录、聊天、待办和剪贴板各 100 条。最多含 40 张截图预览、8 张剪贴板图片预览。时间线依据屏幕记录，按手机本地日期显示。长文本和长对话会截短，容量上限、隐私过滤和保留策略可能进一步减少数量。手机不会读取系统剪贴板。点「复制」仅复制所选内容到本机，五分钟后过期。

**刷新与性能**。电脑端默认关闭。开启后由后台线程约每 15 分钟检查一次，忙碌、锁定或正在处理维护任务时跳过自动更新。无变化时跳过重复写入。手动点「立即同步」可提前导出。iPhone 启动先读本地副本，前台会尝试刷新并约每三分钟检查一次。网络中断、文件损坏或旧版本回流时保留上次通过校验的副本。搜索和新副本处理在后台执行，列表每页 24 条，预览按需加载。同步不读取或改写原有 Google Drive 备份，也不会把整份数据库或电脑主密钥交给手机。

**问答**。本机问答需要用 Xcode 26 或以上构建，且 iPhone 上的 Apple 系统语言模型可用。每次提问只从本地取最多五条相关记录的片段。没有匹配就提示重新搜索。生成内容可能有误，点来源核对原文。使用「实时连接 · 问 AI」时沿用电脑端的 AI 权限，单次提问需要确认，相关文字脱敏后可能发给设置的服务商并消耗点数，不追加桌面聊天。

## 秒传

![iPhone 模拟器的秒传收件列表和长按操作，使用应用内示例数据](iphone-transfer.png)

- **电脑发手机**。将一个或多个文件拖到 DeskMemory 窗口，松到「发到 iPhone」。另一个区域仍是本地导入。也可在「管理连接」里点「发到 iPhone」选文件。内置模式中，进度条表示写入电脑本地发送队列，「等待同步」表示仍在等待上传。网络恢复后电脑自动重试。退出前先等队列清空。
- **手机收件**。在「秒传」查看最近收到的文件。内置模式显示最近 100 项。手机会在连接下次可用时检查未读文件，退出再打开也能看到新收件角标。轻点预览，长按或点右侧菜单可复制图片或文件、分享、存储到「文件」。1 MiB 以内的 UTF-8 纯文本还可直接复制文字。内容按需下载，大文件需要等待下载完成。要长期保留请存到自己的目录。
- **手机发电脑**。在「秒传」点「选文件」或选照片和视频，可多选。也支持拖入单个文件。发送完成前请保持应用打开。内置模式下，「已上传」表示电脑可以接收。电脑联网、解锁并运行 DeskMemory 后自动存到当前用户主目录的 `DeskMemory Drop/From iPhone`。在电脑连接面板点「打开接收文件夹」直达。同名文件自动编号，原件保留。单文件上限 512 MiB。
- **延迟和耗电**。内置模式下，手机在「秒传」页约每 3 秒检查一次文件列表，其他前台页约每 15 秒检查一次，有新文件显示角标。低电量模式间隔约为平时的三倍，连续失败时最长延至 120 秒。进入后台停止检查，回到前台重新检查，没有锁屏推送。电脑约每 6 秒检查一次收件。检查间隔不等于送达时间，上传、服务处理、下载和重试都会增加等待时间。远近都使用同一云端链路，附近没有额外的局域网加速。
- **与记录同步分开**。发文件会触发独立队列，不用等 15 分钟的记录更新。电脑关机后，手机仍可联网读取已上传文件，断网时只能读本机已有的内容。录屏和文件历史不会自动上传所有原文件。

## 可选的实时连接

- **实时访问**。两端登录同一 Tailscale 网络并保持联网，在电脑「实时连接 · 问 AI」按需要开启 AI，显示二维码，三分钟内用手机配对。手机可以走蜂窝网络。实时配对最多七天，仅一部手机。电脑锁定、退出或撤销后，可能需要重新扫码。实时传输使用用户目录的 `DeskMemory Drop`，内部也有 `To iPhone` 和 `From iPhone`。此模式与离线副本分开，不会自动创建离线副本。

## 隐私和清理

- 同步记录使用独立随机密钥和 AES-GCM 加密。密钥保存在手机本机钥匙串。**不要转发离线二维码**。能同时获得二维码和副本的人可以读取记录。
- **内置模式**下，文件和文件名在上传前加密，大小和传输时间可能可见。电脑端发往 iPhone 的临时云端副本由仍在运行且已连接的电脑清理，满 7 天后进入清理范围。手机发来的云端文件在电脑保存成功后删除。停止同步不会自动清除云端已有数据。电脑发送队列在本机保存临时原件，上传确认或手动停止同步后清理。接收文件夹保留原件，请自行管理。
- **文件夹模式**下，传输文件没有额外的 DeskMemory 加密，有目录权限的人可以读取。注意云盘共享和历史版本设置。
- 电脑删除的记录会在下一次成功导出和手机刷新后从当前副本消失。停止同步、退出登录或断开连接不会远程擦除旧副本。需要清除时，电脑点「停止同步」，iPhone 齿轮菜单点「移除离线副本」，并按需清理云盘上的副本、历史版本与收发文件。实时访问需另行断开。
- 手机长期离线时，电脑无法撤回它已有的内容。不要把含隐私记录的手机交给不受信任的人。

## 可复现测试

Mac 在仓库根目录运行 `bash ios/Test.command`。脚本新建临时 iPhone 模拟器，执行单元和界面测试，保留结果到 `ios/build/reports`，仅清理自己创建的模拟器。运行 `python tools/benchmark_phone.py --writer --rounds 5` 可使用生成数据测导出及并发写入。运行 `python tools/benchmark_phone_transfer.py --mib 512` 可在不访问云盘的情况下测量大文件发送期间的写入和搜索，测试会使用临时磁盘空间。

### 真机验收清单

1. 在两端用同一测试 Google 账号完成首次配对。手机关闭 Wi-Fi 改用蜂窝数据。电脑拖入一个文件，在手机等待收件，检查轻点预览和长按复制、分享与保存。记下从松开文件到看到文件、再到预览完成的两段时间。
2. 将手机上的 App 彻底退出。电脑发第二个文件。手机再次打开 App 等待刷新，检查「秒传」角标和文件列表。保持旧账号副本，另用未授权账号尝试配对，失败后检查原账号是否仍可正常打开。
3. 让电脑休眠，手机上传两份同名文件。电脑恢复后，检查接收目录中的文件名、大小和内容。重启电脑端，确认没重复保存。确认文件没有进入记录库。
4. 用同一部手机、相同亮度和网络，在 Xcode Instruments 分别观察前台搜索、秒传页停留、传输大文件和后台静置。记录请求次数、唤醒、CPU 和耗电。低电量模式复测。模拟器跑分无法换算真机耗电百分比。

### 本次内测结果

- [iPhone 构建和测试](https://github.com/ronzma17/DeskMemory/actions/runs/50512573741) 对应 `e1c6ec1`。Xcode 16.4 和 26.3 都通过了真机目标的未签名 Release 编译，各通过 34 项单元测试及 5 项界面测试。使用 3,000 条合成记录，模拟器上的本地查询中位耗时分别为 4.28 毫秒、3.27 毫秒，不含解密和渲染。
- [Windows 和 Apple 芯片 Mac 的构建和测试](https://github.com/ronzma17/DeskMemory/actions/runs/50513221198) 对应 `d96ef7e`。两个平台各通过 128 项测试，打包后完成命令行启动校验，下载后核对了界面和收发模块。Linux 完整回归共通过 1,503 项，跳过 12 项依赖 Windows 的测试，另有 3 条依赖弃用警告。
- 用 Chromium 从磁盘拖入文件，经过真实的桌面 HTTP 接口、临时用户目录、发送队列和加密模块，向模拟 Drive 接口发送。随后模拟手机回传同名文件，验证自动保存、保留原件和记录库不变。还测试了配对失效、断网重试、同名保护、内容损坏、写盘失败后清理临时文件、未读标记、长按菜单以及离线副本重开。
- 未登录真实 Google 账号，未调用收费 AI 服务。Apple 真机签名安装、扫码和 Face ID、真实云盘及蜂窝网络收发、耗电和模型生成效果仍需真机验证。

#### 512 MiB 文件对电脑的影响

Linux 模拟测试使用 10,001 条屏幕记录和 700,002 条 OCR 索引关联，一边加密并发送文件，一边按编号查询、并发写入数据库。发送端使用本地模拟接口，按每秒 32 MiB 接收数据，不包含真实网络或云盘服务。下表是各做三轮后每轮测量值的范围。

| 指标 | 一次性刷盘 | 每写入 8 MiB 分段刷盘 |
| --- | ---: | ---: |
| 传输时查询中位耗时 | 13.3–14.4 毫秒 | 13.2–13.7 毫秒 |
| 传输时记录写入第 95 百分位耗时 | 3.2–4.2 毫秒 | 3.2–3.9 毫秒 |
| 传输时最长单次记录写入耗时 | 294.8–323.6 毫秒 | 30.7–60.3 毫秒 |

最终版本采用分段刷盘，完成前保留临时文件名，写入失败不会把部分文件显示成已收件。以上计时仅覆盖合成负载下的数据库操作，不含屏幕捕获、OCR、用户界面渲染、手机硬件或 Google 服务耗时。不能用这些结果保证每台设备的流畅度或估算手机耗电。
