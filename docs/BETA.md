# DeskMemory • Beta 验收与发布

合入 main 会触发官网部署。不会部署 Cloud Run、配置 Stripe、生成签名安装包或发布 Mac 应用。发布前先在独立预发布环境运行以下步骤。

## 1. 先验证服务器

在仓库根目录安装桌面和测试依赖。测试用临时库，不加载生产环境配置。

```powershell
python -m pip install -r requirements.txt fastapi httpx
python -m pytest -q -rs
python -m pytest -q server/tests/test_billing.py server/tests/test_plan_transitions.py
```

确认后端用例实际执行。只安装桌面依赖时后端测试可能因缺少 FastAPI 被跳过。SQLite 测试会验证同一订单的并发发送和进程重启。仍需在隔离的 Firestore 项目上验证跨实例去重。

## 2. 创建隔离的 Stripe 沙盒

1. 使用独立的 Stripe 沙盒、测试邮箱、临时 Firestore 项目、独立的 relay 和 Webhook secret。不要让正式站点指向测试数据库。测试客户端使用独立的 DESKMEMORY_HOME，核实 settings.json 的 ai_relay_url 和实际登录服务器。不要贴出任何密钥或完整付款链接。
2. 先手工建好原来的价格。老会员按它们续费，1.0.7 和更早的 App 也只认识它们。美元月付订阅 Pro 16.99、Max 100，年付订阅 Pro 179.88、Max 1068。年付每年一次扣款，点数按月更新。点数包为一次性商品 5 和 20 美元。各建一个 Payment Link。核对四个订阅价格 ID 与对应链接一致。
3. 参见 [配置样例](../server/env.example.yaml)。把测试链接 URL 填入 RELAY_CHECKOUT_URL、RELAY_MAX_URL、RELAY_PRO_YEAR_URL、RELAY_MAX_YEAR_URL 和 RELAY_CREDIT_LINKS。用 RELAY_STRIPE_LINKS 将六个 plink_ ID 分别对应 pro、max、pro_year、max_year、credits:3000、credits:13000。启用该映射后，漏配链接不会到账。
4. 另建仅首笔减 8 美元的固定金额 Coupon，限定 Pro 月付。用 RELAY_INTRO_COUPON 填 coupon ID，RELAY_PRO_PRICE_ID 填月付 16.99 的 price ID。首月 8.99 只对该账号首次订阅 Pro 月付开放，之后是订阅时的月付价。已订阅过、年付、Max 及已选手动码的购买不叠加。未配置时首月专用入口不会启用。设好 RELAY_CHECKOUT_SUCCESS 和 RELAY_PORTAL_RETURN。
5. 将测试通知发往预发布服务的 /v1/stripe/webhook。订阅 checkout.session.completed、checkout.session.async_payment_succeeded、checkout.session.async_payment_failed、invoice.paid、invoice.payment_failed、invoice.payment_action_required、invoice.voided、customer.subscription.pending_update_expired、customer.subscription.updated、customer.subscription.deleted、charge.refunded、charge.dispute.created、charge.dispute.closed。注意部署前已结算的订单没有新的去重记录。先核对历史订单，禁止把历史成功单整批重放到正式环境。

6. 在默认门户和邮件登录入口关闭跨套餐切换。给 RELAY_MANAGE_PORTAL_CONFIG 指定仅允许查发票、改卡及到期取消的门户。RELAY_PRO_PORTAL_CONFIG 和 RELAY_MAX_PORTAL_CONFIG 各自只开放本套餐的月付、年付价格，下一步的脚本会让它们在月付改年付时从当天起算一整年。未填配置 ID 时会使用 Stripe 默认门户，需检查它开放了哪些操作。
7. 现在卖的价格用脚本建，不用在网页上点。在 Cloud Shell 的仓库根目录运行 `python3 -m server.tools.stripe_plans beta`，它会列出缺什么，不改动任何东西。加上 `--make` 才建：
   - Pro 月付 20、年付 204，Max 月付 200、500，年付 2136、5340，点数包 5、20、50、100 美元（2,000、8,000、20,000、40,000 点）。各一个价格和一个 Payment Link，付款页的设置照抄原来同类的链接。Max 更大的两档不收优惠码，否则给便宜套餐做的优惠码也能用在它们上面。
   - 首月减 11.01 美元的 Coupon，以及 Pro、Max 200、Max 500 各自的门户。两套 Pro 价格不能放进同一个门户。
   - 这三个门户和原来的两个，`billing_cycle_anchor` 都设成 `now`。不设的话，较新的订阅在月付改年付时会保留原来的续费日，只收到那天为止的钱。原来两个门户的其他设置不动。

   脚本读 Beta 服务现有的密钥和设置，不会打印密钥。服务器的密钥缺权限时，会写出缺哪几项和密钥的最后四位，补上之前不给出下面的变量。可以反复运行，已有的不再建，在 Stripe 里被改动过时会停下说明原因。最后打印一个变量 RELAY_STRIPE_SETUP，整段贴进 Cloud Run 后才开始卖。它里面的设置也可以用自己的名字单独加，单独加的优先。
8. 在 App 里试之前，先在同一个目录装好 `server/requirements.txt` 和 `httpx`，运行 `python3 -m server.tools.stripe_check`。它在沙盒里补齐第 7 步要建的东西，在 Cloud Shell 里启动这份代码的服务器（用 Beta 的设置和一个空的数据库），再用 Stripe 的测试卡把首月、升级、降档、月付改年付、一个月后的续费、自动加购、扣款失败、退款和删号走一遍。不动 Beta 服务，不发邮件，不调用 AI，只接受测试密钥。最后删掉它建的测试客户，有一项不对就以 1 退出。
9. 先部署 Beta 服务端，再连接新版测试客户端。只有 App 内的“升级”和“降级”会走这个流程。逐一检查官网、旧客户端、旧付款链接和门户，避免已订阅用户绕开确认页重复下单。点数包的公开付款链接仍可能被直接访问。

### 新人礼包（购买订阅前）

1. 用从未领过礼包的设备和新的免费测试账号。先以访客身份使用几分钟，再登录。确认进度保留，登录不发放礼包。
2. 累计使用未满 10 分钟时不能领取。满 10 分钟后先不点领取，切换页面并重新登录，确认礼包仍待领取，点数和 AI 整理体验都没有开始。浏览器测试时保持 Beta 页面可见，结束测试进程会清除临时资料和本地进度。
3. 手动点击领取。确认成功后播放动画，动画结束后才显示「已领取礼包」（Gift claimed）。核对只增加 1,000 点，赠送点数和 AI 整理体验都从领取成功时起算 30 天。重复点击、刷新或重新登录不会再次发放或延长有效期。

### 用桌面托盘测试付款

从源码仓库根目录运行 `python -m deskmemory tray --beta`。Windows 也可以用 `pythonw -m deskmemory tray --beta` 隐藏终端。需要安装桌面依赖，Windows 还需要 WebView2。只有 Beta 的四项 readiness 全为 true 才会启动。没有全为 true 时，打开服务器的 /v1/beta/readiness，`check` 里列着还没填或填得不对的变量名。请确认托盘标识为 DeskMemory BETA，窗口右下角显示 BETA / TEST ONLY，只使用测试账号和 Stripe 测试卡。

Windows 使用 %LOCALAPPDATA%\DeskMemory-Beta，Mac 使用 ~/Library/Application Support/DeskMemory-Beta。退出后保留 Beta 登录和本地记录。录制仍需同意，启用后可能保存真实屏幕内容，请使用测试桌面。为避免全局快捷键冲突，建议先退出普通托盘。Beta 不设置开机启动和桌面快捷方式，不提供 Drive 或应用升级。测试完请从托盘退出 Beta。只想临时验收付款且不运行录制器时，使用 `python tools/beta_desktop.py`。

## 3. 从优惠码走到到账

续费、延迟付款、争议和多实例测试见 [Beta 账单验收](BETA_BILLING.md)。

先在当前 PowerShell 进程安全加载测试密钥到 STRIPE_SECRET_KEY。占位符替换成沙盒链接 ID。以下命令会在沙盒中创建优惠和修改测试链接。使用新的后缀避免重复创建。

```powershell
if ($env:STRIPE_SECRET_KEY -notmatch '^(sk|rk)_test_') { throw 'Sandbox key required' }
python -m server.tools.stripe_promo links plink_TESTPRO plink_TESTMAX
python -m server.tools.stripe_promo shared BETA20 --percent 20 --until 2027-12-31
python -m server.tools.stripe_promo single BETA100 --percent 100 --count 1
python -m server.tools.stripe_promo test-free plink_TESTPRO
```

test-free 只创建一个独立结账页检查金额。它没有替代原链接和 App 的完整测试。管理员预览里的 PREVIEW100 也仅验证界面。

| 场景 | 从 App 开始操作 | 必须核对 |
|---|---|---|
| 首月 | 真实测试号 A 不填优惠码，选 Pro 月付 | 首期税前 8.99，次期恢复 20。取消后再购不可再次领取 |
| 八折 | 新账号 B 在订阅页输入 BETA20，点使用，打开 Pro 月付 | 原价 20，税前 16.00，不与首月优惠叠加。沙盒用 4242 4242 4242 4242、未来日期和测试 CVC。发票、套餐和到期日一致 |
| 全免 | 新账号 C 使用 BETA100，走原始链接 | 应付 0，检查是否需要银行卡。完成后收到 no_payment_required 且金额为 0，只开通一次。另一个用户再次兑换失败 |
| 失效 | 停用或耗尽优惠，尝试过期码，下单前撤销 | 最终金额重新确认，取消后无新增权益 |
| 年付 | 两个新测试号分别点 Pro 和 Max 年付 | 卡片大字是折合每月的价格，旁边写着省百分之几，小字是一次付的全年总价。确认页与结账页都是全年总价，年付到期日正确。点数和月付一样分期重置，不会一次发放全年。取消不抹掉当期余额 |
| Pro 升 Max | 在已付费 Pro 当期中途，分别测试月转月、月转年、年转月、年转年 | Pro 月付按剩余已付费时间抵扣，年付只抵尚未开始的完整订阅月。先看应付金额，返回不扣费。确认后沿用同一订阅 ID，按确认时刻重算一个月或一年，核对扣款、发票起止和下次续费日。账单付清才切换 |
| 验证与拒付 | 触发额外验证，测试付款失败、验证过期、网络超时和重复点击 | 未付保留原 Pro 到期日和权益，继续付款使用同一账单。验证过期可重试。付款成功后重放旧发票不得回退套餐 |
| Max 降 Pro | 同样覆盖四种周期，预约后再撤销一次，并模拟撤销失败 | 当下保留 Max 且无新扣款。撤销成功才清除预约。到原 Max 实际期末，首张 Pro 发票付清才开通 Pro。不能把续费宽限期加到切换日 |
| Max 换档 | 分别从 Pro、Max 100 升到 200 和 500，再从 500 预约降到 200、100 和 Pro。降到 200 生效后，再预约降到 Pro。200 或 500 月付改年付 | 升档立即生效，上次重置后已用的点数带过去。降档到期才换，新的一期点数从零开始。月付改年付也沿用上次重置后已用的点数。发票金额、`max_size` 和点数上限一致 |
| 月付改年付 | Pro、Max 100、200、500 各试一次，在确认页付款 | 当天扣一整年的钱，减去这个月没用完的部分。下次续费是一年后的同一天，会员页和 Stripe 一致 |
| 老价格的 Pro | 用映射为 pro 和 pro_year 的原价链接各订一个，再从 App 里月付改年付、升 Max、从 Max 降回 Pro | 会员页和收据显示 16.99 或 179.88，改年付仍是 179.88。升到 Max 后再降回 Pro，按 20 或 204 |
| 停止续费 | 确认后立即刷新，再从门户恢复 | 状态与 Stripe 一致，已付费时长不变 |
| 余额与退款 | 订阅到期后用加购余额提问。模拟重复下单并让退款第一次失败 | 余额仍可用于基础模型，不解锁订阅权益。退款未确认时显示处理中。核对 Stripe 重试、告警和账单，确认只退一次 |
| 重投 | 购买一笔 5 美元点数包，重发同一测试通知，重启服务再重发 | 总共只增加 2000，核对会话、发票、事件与余额。另购第二笔应再加 2000 |
| 未付款 | 模拟 unpaid，随后分别模拟延迟失败和成功 | 未付或延迟失败不发权益；延迟成功只发一次 |
| 收尾 | 用测试时钟或测试订阅推进续费，测试拒付、退款和同套餐月付转年付 | 对账后再开放收费。人工核实历史重复发放、异常退款和漏发队列 |

### Pro 年付升级的抵扣验收

按 Pro 年付发票的本期起点（UTC）逐月计算。已开始的月份不抵扣。用折后年费乘以尚未开始的完整月数，再除以 12，最后向下取整到美分。以下各行使用独立测试账号，金额为美元，无税、无原有账单余额或其他费用。

| 原年费和升级时间 | 剩余完整月数 | 抵扣额 | Max 月付应付 | Max 年付应付 |
|---|---:|---:|---:|---:|
| 204，购买后一天 | 11 | 187.00 | 0.00，余 87.00 | 881.00 |
| 204，第二个订阅月刚开始 | 10 | 170.00 | 0.00，余 70.00 | 898.00 |
| 204，第九个订阅月 | 3 | 51.00 | 49.00 | 1,017.00 |
| 204，最后一个订阅月 | 0 | 0.00 | 100.00 | 1,068.00 |
| 折后 163.20，购买后一天 | 11 | 149.60 | 0.00，余 49.60 | 918.40 |
| 原价 179.88，购买后一天 | 11 | 164.89 | 0.00，余 64.89 | 903.11 |

在 Windows 和 macOS 上都核对升级前的报价、成功弹窗和「设置 → 订阅 → 账单余额与抵扣明细」。用首行月付示例验证，重启后应能看到升级时剩余 87.00 美元。若无其他交易，下一张 100 美元账单抵扣后应付 13.00 美元。点「刷新」，当前可用余额应为零，最近一次升级记录仍显示当时的 87.00 美元。AI 点数单独显示。查询失败应提示重试，不能显示为零。只有新版确认的年付升级才生成这条历史记录，旧发票可从「管理订阅」查看。

在本地固定服务端时钟验证跨月确认。假设年付从 2027-01-31 12:00:00 UTC 开始，2 月 28 日 11:59:59 预览升 Max 月付，12:00:00 再确认。两次应付都为零，但抵扣额已变，旧报价应失效，要求重新确认且不生成账单。下一个订阅月从 3 月 31 日 12:00:00 开始。短月只影响当月，闰年二月使用 29 日。仅推进 Stripe 测试时钟不会改变服务端时间。

月付会员升级时，这个月剩下的时间每秒都在变少，Max 200 大约两分钟就少 1 美分。所以报价按五分半钟后的应付金额给，五分钟内确认都有效，不会因为差 1 美分要求重新确认。实际扣款不会比报价多，可能少 1 到 3 美分。年付的抵扣按完整的月算，报价和扣款一致。

Max 年付升到更大的一档，用同样的方法计算。例如 Max 100 年付 1068，购买后一天升 Max 200 年付，剩余 11 个完整月，抵扣 979.00，应付 1157.00。

[Stripe 测试说明](https://docs.stripe.com/testing) · [支付状态](https://docs.stripe.com/api/checkout/sessions/object) · [回调重投](https://docs.stripe.com/webhooks)

## 4. Windows

安装 Python 3.12 和 Inno Setup 6.5+（简体中文语言文件），在 Windows x64 执行 `.\\packaging\\build_installer.ps1`。将生成的 Setup 复制到无开发工具的干净账户，核验签名、哈希、快捷方式、覆盖升级、卸载保留数据和旧程序迁移。安装向导不设置开机启动。未开启时，在应用内首次进入约 15 分钟后提醒，此后每 7 天，周提醒可关闭。检查锁屏、小窗口、重开、已开启、永久关闭。便携 ZIP 和 Store 原有启动设置单独验证。

## 5. macOS 14+ 开发预览

使用独立测试账户和 Python 3.12 虚拟环境。安装 SQLCipher 及其构建依赖后运行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m deskmemory.mac_preview
```

默认用生成的测试图跑 Vision、SQLCipher、Keychain 和重新打开后的搜索，不抓屏。首次使用会创建本机钥匙串包装密钥，钥匙串不可用时停止。不要删除正在使用的钥匙串条目。旧的开发明文文件需要从加密备份恢复。

仅在测试桌面上执行 `python -m deskmemory.mac_preview --capture-once`。若被拒绝，在系统隐私设置允许录屏后重新打开终端。测试只在内存中识别一次主屏，输出尺寸和行数。

如需从源码编译 SQLCipher，请先安装 Xcode Command Line Tools、Homebrew 的 sqlcipher、支持 Tk 的 Python 3.12。安装 requirements 前可设置以下变量。

```sh
export CFLAGS="-I$(brew --prefix sqlcipher)/include -I$(brew --prefix sqlcipher)/include/sqlcipher"
export LDFLAGS="-L$(brew --prefix sqlcipher)/lib"
export PKG_CONFIG_PATH="$(brew --prefix sqlcipher)/lib/pkgconfig"
```

在独立 macOS 测试账户中运行以下命令。临时目录只隔离本地记忆，钥匙串与登录项仍属于当前系统账户。只在测试桌面授权录屏。

```sh
export DESKMEMORY_HOME="$(mktemp -d)"
python -m deskmemory tray
```

- 先拒绝录屏，确认没有截图，授权并重启后搜一段测试文字。换到左侧副屏、Retina 和全屏应用，测试跟随前台、热插拔、隐私遮罩及锁屏。分别检查 Safari 和 Chrome 无痕窗口，窗口标题不一定能反映隐私状态。
- ⌥＋反引号（波浪号键，不按 Shift） 截图。第一次单击选择窗口或屏幕，出现工具栏，再单击复制。检查框选、画笔、马赛克、中英文、⌘Z、⌘S、截图库与 OCR。单次手动截图限前台所在屏幕。
- 首次打开剪贴板应直接显示列表，无需选择 AI 检索。测试文本、图、文件、置顶、搜索、删除、清空、锁定和暂停。⌥V 开关面板，⌥1–9 按顺序使用。不给辅助功能权限时仅复制，手动 ⌘V。授权后在文本编辑器验证，切换焦点不能误粘贴。确认仅在主动询问复制内容时使用匹配的文字，并验证关闭 AI 检索后重启仍保持关闭。
- ⌥M 呼出搜索，⌥P 暂停与恢复。测试快捷键冲突、关闭主窗口保留面板、重复启动、登录项、提醒、浅深色与三种语言。
- 用隔离的测试数据检查加密数据库、钥匙串拒绝、重启、恢复、Drive、问答与聊天。勿连接生产账户。测试结束后关闭登录项并从菜单栏退出。
- 本机打包需先在虚拟环境安装 `python -m pip install 'pyinstaller>=6.10'`，再运行 `bash packaging/macos/build.sh`。在 dist/mac-架构 下解压开发包，验证启动与授权；分别在 Apple Silicon 和 Intel 上构建测试。仅限本机临时签名，未公证，不能公开分发。发布前需稳定签名、独立更新源、升级测试和公证。
