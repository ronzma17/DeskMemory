# DeskMemory iPhone 内测指南

## 第一次连接

1. 在电脑打开 **设置 → 通用 → iPhone → 管理连接**，停留在「离线同步」。也可从「文件」页点手机图标。
2. 点 **iCloud** 或 **Google Drive**。首次导出时有动态提示，准备好后出现二维码。
3. 打开 iPhone 上的 DeskMemory，点 **扫码连接电脑**。按下表完成首次授权。手机会自动下载、校验和保存加密副本，完成后进入搜索页。

| 服务 | 电脑 | iPhone |
| --- | --- | --- |
| iCloud | 支持 iCloud 的 Mac 签名版，使用系统 Apple 账户 | 使用同一 Apple 账户，两端开启 iCloud 云盘后扫码即可 |
| Google Drive | Mac 或 Windows，已有 Drive 权限时直接复用，否则在浏览器授权 | 扫码后按提示选择同一 Google 账号，无需安装 Drive 客户端 |

![Mac 的配对选择页，中文演示](iphone-pairing.png)

手机成功导入后，会尝试发送一条不含账号、文件或设备名的确认消息。电脑收到确认后自动收起二维码并显示「iPhone 已配对」。这表示导入成功，手机可以离线使用。若云端延迟或确认未送达，以手机显示的副本时间和可搜索的内容为准。手机仍在等待时不用重复扫码。如果超时，请检查两端账号和网络，在当前页面点「重试」。**不要将二维码发给其他人。**

![Mac 收到手机导入确认后的界面，使用模拟数据](iphone-connected.png)

**旧版升级**　已配对的文件夹继续自动同步，更新软件不会自动迁移或清除旧数据。要体验新流程，请先确认已安装支持所选服务的版本，等在途文件收完并另存重要收件，再在电脑「管理连接」里停止旧同步，重新选服务。在手机齿轮菜单里扫码换到新连接。新连接导入成功后会替换旧配对和收件缓存。只有旧版文件夹二维码仍会打开文件选择器。

**出门前**　确认手机有最新副本。电脑休眠后仍可查询已经同步的记录。搜索无需联网，远程收发文件需要联网，但两端无需连接同一个 Wi-Fi。

![iPhone 模拟器预览，使用应用内示例数据](iphone-preview.png)

## 开发者构建与验收

下列配置由开发者完成。预览包不带 Apple iCloud 签名，Google 登录取决于是否注入对应的 iOS 客户端 ID。模拟器和普通 Python 进程无法验证两台签名设备的原生 iCloud 配对。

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

模拟器预览与测试记录见 [iPhone 构建](https://github.com/ronzma17/DeskMemory/actions/runs/50525367137)。下载对应 Xcode 的压缩包，解压里面的 `DeskMemory-Simulator.zip`，将 `DeskMemory.app` 拖入已启动的兼容模拟器。

### 2. 启动电脑版

从菜单栏退出原版，确认之前启动的 `python -m deskmemory ui` 或 `tray` 已退出。不要同时运行两个会使用同一数据目录的实例。开发版复用当前用户的 DeskMemory 数据，建议先用无敏感信息的测试账号。

从 [电脑端构建](https://github.com/ronzma17/DeskMemory/actions/runs/50525901539) 底部 Artifacts 下载 Windows 或 Apple 芯片 Mac 预览包，需登录 GitHub，保留 7 天。Windows 完整解压后启动 `DeskMemory.exe`。Mac 预览包解压内层 `*-arm64-local.zip`，仅为临时签名，未经公证。也可以在测试目录中用已有环境运行 `"$HOME/DeskMemory/.venv/bin/python" -m deskmemory tray`。这些方式可预览配对界面，或配合已配置 OAuth 的 iPhone 测试 Google Drive。

### 3. iCloud 原生签名

同一 Apple 开发团队需为两端开启 [iCloud Documents](https://developer.apple.com/documentation/xcode/configuring-icloud-services)，把两个 App ID 都关联到 `iCloud.com.mydeskmemory.companion`。只需这个容器，无需创建用户文件夹。打开 Xcode，检查目标的 Signing & Capabilities 中已勾选 iCloud Documents 和共享容器，默认 iOS Bundle ID 为 `com.mydeskmemory.companion`。模拟器不带该权限。

Mac App ID 为 `com.mydeskmemory.deskmemory`。两种本机签名方式任选其一。先退出运行中的 DeskMemory，避免测试时打开旧窗口。

**用 Developer ID 在当前 Mac 上测试**。开发者后台在 Profiles → Distribution → Developer ID 选择上述 Mac App ID 和本机持有私钥的 Developer ID Application 证书。把下载的描述文件保留在 `~/Downloads/DeskMemory.provisionprofile`。在现有测试工作目录下执行以下命令。

```bash
source "$HOME/DeskMemory/.venv/bin/activate"
bash packaging/macos/build.sh --icloud-local --launch
```

脚本会自动匹配钥匙串中的签名身份。如文件改过名，请在运行前用 `export DM_ICLOUD_PROFILE="/实际路径/文件名.provisionprofile"` 指向下载的文件。只需本机签名，无需注册这台 Mac。生成的 App 位于 `dist/mac-*/icloud-local.*/DeskMemory.app`，验证签名与权限后启动。再次打开时可直接双击该 App。此包仅供本机测试，不提交公证、不生成安装镜像，请勿分发。

应用使用 `~/Library/Application Support/DeskMemory-PairTest` 里的登录状态和本地记录，不会改写正常版本的登录启动项。首次使用这个目录可能需要登录。该目录与主库独立，云账号和收件目录仍可能共用。测试时请用无敏感信息的文件。换到新配对前先将手机上的重要收件另存。

**用 Apple Development 在已注册的 Mac 上测试**。将匹配的 Apple Development 签名证书和私钥安装到登录钥匙串，下载包含此测试 Mac 的 Mac 开发描述文件。以下命令假设文件名是 `DeskMemory.provisionprofile`，已有开发环境包含 PyInstaller。脚本会核对团队、应用、容器、有效期和证书，签名后验证实际授权，再自动启动。

```bash
cd "$HOME/DeskMemory-iPhone"
source "$HOME/DeskMemory/.venv/bin/activate"
DM_ICLOUD_PROFILE="$HOME/Downloads/DeskMemory.provisionprofile" bash packaging/macos/build.sh --icloud-dev --launch
```

正式分发使用匹配的 Developer ID 描述文件，设置 `DM_ICLOUD_PROFILE`、`DM_SIGN_IDENTITY` 和 `DM_NOTARY_PROFILE` 后运行 `bash packaging/macos/build.sh --icloud-release`。若签名或系统 Apple 账户不可用，应用会显示错误，不会自动改用本地文稿目录。Windows 提供 Google Drive。

### 4. Google Drive 登录

**只需开发者在发布前配置一次。** 在桌面端登录所用的同一个 [Google Cloud 项目](https://console.cloud.google.com/auth/clients) 中启用 Drive API，创建类型为 iOS 的 OAuth 客户端。Bundle ID 必须和签名目标一致，工程默认值为 `com.mydeskmemory.companion`。若应用处于 Google 测试状态，把测试账号列入许可名单。

从 Google 下载 iOS 客户端的 plist，在仓库根目录运行下面的命令，将路径替换为实际文件路径。脚本只读取本地配置，检查 Bundle ID，并将公开的客户端 ID 写入工程的两个构建配置。重新打开工程后选真机运行。

```bash
python3 tools/configure_iphone_google.py "$HOME/Downloads/GoogleService-Info.plist"
open ios/DeskMemory.xcodeproj
```

也可以把完整的 iOS OAuth 客户端 ID 作为脚本参数，或手动在 Xcode 的 DeskMemory 应用目标 → Build Settings 搜索 `DESKMEMORY_GOOGLE_IOS_ID`，将 Debug 和 Release 的占位值改成该客户端 ID 去掉 `.apps.googleusercontent.com` 后缀的部分，重新构建。工程会生成回调 URL Scheme。只用公开的 iOS 客户端 ID，勿填入桌面端 ID、客户端密钥或令牌。参见 [Google iOS 凭据说明](https://developers.google.com/identity/sign-in/ios/start-integrating) 和 [Drive 应用数据目录](https://developers.google.com/workspace/drive/api/guides/appdata)。

CI 可在 GitHub Actions 仓库变量 `DESKMEMORY_GOOGLE_IOS_CLIENT_ID` 填完整的公开 iOS 客户端 ID，后续构建会自动配置。没有配置时模拟器仍可体验演示。用两个同属一个 Google Cloud 项目的 OAuth 客户端分别授权，不在二维码中传送登录令牌。配对不会启动整库备份或恢复。

切换账号前先等发送队列清空。电脑授权变化会停用原队列，避免传到其他账号。若需重新配对，先保存未发出的原件，停止同步会清除本机未上传的临时副本。

#### 验收离线

在手机查一条已同步的编号，让电脑休眠，再让手机开飞行模式，退出后重开 DeskMemory。用 Face ID 或设备密码解锁，再查同一编号并打开详情。检查时间线、聊天、待办和剪贴板。若之前选过实时连接，可在齿轮菜单切回「使用离线副本」。

## 在外面能做什么

| 功能 | 电脑关机、手机断网 | 联网后 |
| --- | --- | --- |
| 搜索、时间线、聊天、待办、剪贴板 | 搜已同步的标题、应用、文字、聊天内容，按天浏览，查看已存的预览 | 手机读取电脑已发布的新版。只有电脑再次工作时才能导出新记录 |
| 本机问答 | 支持本机模型的设备可用已保存记录回答。模型不可用时「相关记录」按关键词、日期和类型查找原文 | 不自动向外部模型发送内容 |
| 文件记录 | 查看名称、时间和可用的摘要 | 原文件需在电脑端单独拖到「发到 iPhone」 |
| 秒传 | 已接收的文件可以离线打开。需长期保留时长按，存到「我的 iPhone」 | 手机可获取上传完成的文件。电脑离线时，手机已上传的文件等电脑恢复后自动收取 |
| 电脑端 AI、更多历史与可用大图 | 只可查看此前同步的内容 | 可选实时连接需要电脑唤醒并运行 DeskMemory |

**离线范围**。总计最多 3,000 条，包括 1,800 条屏幕文字、500 条浏览记录、400 条文件记录、聊天、待办和剪贴板各 100 条。最多含 40 张截图预览、8 张剪贴板图片预览。时间线依据屏幕记录，按手机本地日期显示。长文本和长对话会截短，容量上限、隐私过滤和保留策略可能进一步减少数量。手机不会读取系统剪贴板。点「复制」仅复制所选内容到本机，五分钟后过期。

**刷新与性能**。电脑端默认关闭。开启后由后台线程约每 15 分钟检查一次，忙碌、锁定或正在处理维护任务时跳过自动更新。无变化时跳过重复写入。应用重启后会自动尝试更新，忙碌时稍后重试。iPhone 启动先读本地副本，前台会尝试刷新并约每三分钟检查一次。网络中断、文件损坏或旧版本回流时保留上次通过校验的副本。搜索和新副本处理在后台执行，列表每页 24 条，预览按需加载。同步不读取或改写原有 Google Drive 备份，也不会把整份数据库或电脑主密钥交给手机。

**问答**。本机问答需要用 Xcode 26 或以上构建，且 iPhone 上的 Apple 系统语言模型可用。每次提问只从本地取最多五条相关记录的片段。没有匹配就提示重新搜索。生成内容可能有误，点来源核对原文。使用「实时连接 · 问 AI」时沿用电脑端的 AI 权限，单次提问需要确认，相关文字脱敏后可能发给设置的服务商并消耗点数，不追加桌面聊天。

## 秒传

![iPhone 模拟器的秒传收件列表和长按操作，使用应用内示例数据](iphone-transfer.png)

### 从电脑发到 iPhone

1. 把文件拖入 DeskMemory 窗口，松到「发到 iPhone」区域。也可以从「文件」页面的 iPhone 入口点「发到 iPhone」选择多个文件。本地导入区域只加入记忆库。
2. 内置 Google Drive 模式先把原件复制到发送队列，随即开始加密和上传。「等待同步」时可以继续使用电脑，断网恢复后电脑自动重试。「已上传」表示云端已经收到，手机此时可以下载。关闭电脑前请等上传完成。
3. 在 iPhone 打开「秒传」。进入时立即检查，在这个页面停留期间约每秒检查一次，低电量模式也一样。发现新文件后自动依次接收，底部显示正在接收、文件名、百分比和取消按钮。进度条到达 100% 前会完成文件校验和保存。小文件可能直接出现「接收完成」。失败或取消的项目可手动重试。
4. 轻点文件预览，长按或点右侧菜单可复制图片或文件、分享或存储到「文件」。1 MiB 以内的 UTF-8 纯文本还可直接复制文字。

### 从 iPhone 发到电脑

1. 在「秒传」点「选文件」，也可以选择照片、视频或拖入单个文件。支持多选，单个文件上限 512 MiB，发送完成前请保持应用打开。Google Drive 模式中，手机显示「已上传」后电脑可接收。
2. 联网、解锁并运行 DeskMemory 的电脑会自动接收。Google Drive 模式窗口可见时约每秒检查一次，显示正在接收、实际进度和保存完成。完成消息上的「打开接收文件夹」直达主目录下的 `DeskMemory Drop/From iPhone`。同名文件自动编号，原件保留。
3. 电脑仅在托盘运行时，Google Drive 模式恢复约每 6 秒检查一次。收件后尝试显示系统通知，同一批文件合并提醒，不显示文件名。专注模式、全屏、系统通知设置等可能影响提醒。电脑休眠期间已上传的文件会等待电脑恢复。
4. 原生 iCloud 模式会自动下载占位文件，收到后复制到同一个本机收件目录。云端传输由系统安排，界面先提示接收中，本机复制时再显示进度。
5. 旧版文件夹模式由系统云盘传输文件。电脑只在检测到新的本地文件且元数据稳定后提示，不显示云盘后台下载百分比。云端占位符、未完成文件及已存在的文件会被跳过。收件目录超过 8,192 项时暂停文件夹提醒，不影响文件同步。

### 自动接收范围与流量

- **离线文件**。内置和文件夹模式下，手机把已接收的文件保存在受系统数据保护的本机目录中，按接收时间保留约 7 天，最多 100 项、总计 1 GiB，超出时优先清理较早的文件。移除或替换离线配对会清除该配对的收件缓存。重要文件请长按并另存到「我的 iPhone」。
- **首次配对**。只自动接收最近 15 分钟内最多 5 项，合计最多 512 MiB。重开后首次检查已有配对时，自动接收未读文件最多 10 项，合计最多 512 MiB。后续新收件队列最多 20 项、1 GiB，超出范围的文件仍可在列表手动下载。Google Drive 模式列出最近 100 项。文件夹及实时模式以各自的列表为准。
- **速度和耗电**。手机在其他前台页面约每 15 秒检查列表，低电量模式下约每 45 秒检查，显示未读角标。切后台即停止检查，没有锁屏推送。连接异常会自动降低频率，避免并发请求。打开「秒传」会自动下载新文件，包括使用蜂窝数据时，大文件可能消耗较多流量。每秒检查一次指正常网络下的检查间隔。上传、云端处理和下载另需时间。远近走同一云端链路，无需同一 Wi-Fi。
- **与记录同步分开**。发文件会触发独立队列，不用等 15 分钟的记录更新。电脑关机后，手机仍可联网读取已上传文件，断网时只能读本机已有的内容。录屏和文件历史不会自动上传所有原文件。

## 可选的实时连接

- **实时访问**。两端登录同一 Tailscale 网络并保持联网，在电脑「实时连接 · 问 AI」按需要开启 AI，显示二维码，三分钟内用手机配对。手机可以走蜂窝网络。实时配对最多七天，仅一部手机。电脑锁定、退出或撤销后，可能需要重新扫码。实时传输使用用户目录的 `DeskMemory Drop`，内部也有 `To iPhone` 和 `From iPhone`。此模式与离线副本分开，不会自动创建离线副本。

## 隐私和清理

- 同步记录使用独立随机密钥和 AES-GCM 加密。密钥保存在手机本机钥匙串。**不要转发离线二维码**。能同时获得二维码和副本的人可以读取记录。
- **Google Drive 模式**下，文件和文件名在上传前加密，大小和传输时间可能可见。电脑端发往 iPhone 的临时云端副本由仍在运行且已连接的电脑清理，满 7 天后进入清理范围。手机发来的云端文件在电脑保存成功后删除。停止同步不会自动清除云端已有数据。电脑发送队列在本机保存临时原件，上传确认或手动停止同步后清理。接收文件夹保留原件，请自行管理。
- **iCloud 原生模式**使用应用专属容器。秒传文件由 iCloud 保护，记录副本另外经过 DeskMemory 加密。原生容器中的收发文件会占用 iCloud 配额，停止配对不会删除它们。
- **旧版文件夹模式**下，传输文件没有额外的 DeskMemory 加密，有目录权限的人可以读取。注意云盘共享和历史版本设置。
- 电脑删除的记录会在下一次成功导出和手机刷新后从当前副本消失。停止同步、退出登录或断开连接不会远程擦除旧副本。需要清除时，电脑点「停止同步」，iPhone 齿轮菜单点「移除离线副本」，并按需清理云盘上的副本、历史版本与收发文件。实时访问需另行断开。
- 手机长期离线时，电脑无法撤回它已有的内容。不要把含隐私记录的手机交给不受信任的人。

## 可复现测试

Mac 在仓库根目录运行 `bash ios/Test.command`。脚本新建临时 iPhone 模拟器，执行单元和界面测试，保留结果到 `ios/build/reports`，仅清理自己创建的模拟器。运行 `python tools/benchmark_phone.py --writer --rounds 5` 可使用生成数据测导出及并发写入。运行 `python tools/benchmark_phone_transfer.py --mib 512` 可在不访问云盘的情况下测量大文件发送期间的写入和搜索，测试会使用临时磁盘空间。

### 真机验收清单

1. 分别用同一 Apple 账户和同一 Google 账号测试。确认两种新二维码均无需选择文件夹，出现导入回执后二维码自动消失。手机关闭 Wi-Fi 改用蜂窝数据。电脑拖入一个文件，在手机等待收件，检查自动下载进度，断网后验证轻点预览和长按复制、分享与保存。分别记录从松开文件到上传完成、再到接收完成的时间。
2. 将手机上的 App 彻底退出。电脑发第二个文件。手机再次打开 App 等待刷新，检查「秒传」角标和文件列表。保持旧账号副本，另用未授权账号尝试配对，失败后检查原账号是否仍可正常打开。
3. 让电脑休眠，手机上传两份同名文件。电脑恢复后，检查接收目录中的文件名、大小和内容。重启电脑端，确认没重复保存。确认文件没有进入记录库。
4. 用同一部手机、相同亮度和网络，在 Xcode Instruments 分别观察前台搜索、秒传页停留、传输大文件和后台静置。记录请求次数、唤醒、CPU 和耗电。低电量模式复测。模拟器跑分无法换算真机耗电百分比。

### 扫码流程测试结果

- [iPhone 自动测试](https://github.com/ronzma17/DeskMemory/actions/runs/50525367137) 对应 `5aa294d`。Xcode 16.4 和 26.3 都完成了面向真机的未签名 Release 编译。每套模拟器通过 50 项单元测试和 6 项界面测试，覆盖扫码分流、导入确认、断网重开及旧副本保护。已核对两份模拟器预览包，均未配置 Google 登录。
- [电脑端自动测试](https://github.com/ronzma17/DeskMemory/actions/runs/50525901539) 对应 `6b27f04`。Mac 通过 186 项，Windows 通过 183 项并跳过 3 项，Chromium 通过 30 项。两个桌面预览包均已核对同步模块和界面资源。Linux 本地完整回归通过 1,575 项，跳过 13 项，另有 3 条依赖弃用警告。
- 使用隔离的测试资料，在 Chromium 中解码屏幕上的二维码。用模拟 iCloud 容器、模拟 Google 授权和 Drive API 验证首次配对、传输、导入回执、撤销权限后再授权、失败重试、自动更新和账号切换保护。测试不发送真实文件。
- Apple 真机签名安装、真实账号配对、跨网传输速度及耗电仍需实测。旧版文件夹连接的真机测试不覆盖新版原生配对。

#### 之前的本地模拟计时

两套 iPhone 模拟器都运行了自动收件测试。打开秒传页再写入一个约 1 MiB 的合成文件，等待自动下载并删除测试同步目录，验证仍能读取完整内容。Xcode 16.4 和 26.3 完成整项测试分别用时 1.081 秒和 1.072 秒，数据源为模拟器本地文件夹。

使用真实桌面窗口、应用 HTTP 接口、加密与写盘代码，模拟 Google Drive 已有一份可供接收的小文件。窗口可见，使用默认的 1 秒检查间隔，连续回传 8 个文件。从模拟云端可见到本机保存，8 次测得 0.27–0.99 秒。从模拟云端可见到界面显示，测得 0.45–1.18 秒。计时不包含手机上传和真实云端网络时间，实际跨网耗时还需真机测量。

#### 512 MiB 文件对电脑的影响

Linux 模拟测试使用 10,001 条屏幕记录和 700,002 条 OCR 索引关联，一边加密并发送文件，一边按编号查询、并发写入数据库。发送端使用本地模拟接口，按每秒 32 MiB 接收数据，不包含真实网络或云盘服务。下表是各做三轮后每轮测量值的范围。

| 指标 | 一次性刷盘 | 每写入 8 MiB 分段刷盘 |
| --- | ---: | ---: |
| 传输时查询中位耗时 | 13.3–14.4 毫秒 | 13.2–13.7 毫秒 |
| 传输时记录写入第 95 百分位耗时 | 3.2–4.2 毫秒 | 3.2–3.9 毫秒 |
| 传输时最长单次记录写入耗时 | 294.8–323.6 毫秒 | 30.7–60.3 毫秒 |

最终版本采用分段刷盘，完成前保留临时文件名，写入失败不会把部分文件显示成已收件。以上计时仅覆盖合成负载下的数据库操作，不含屏幕捕获、OCR、用户界面渲染、手机硬件或 Google 服务耗时。不能用这些结果保证每台设备的流畅度或估算手机耗电。
