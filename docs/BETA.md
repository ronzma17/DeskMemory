# DeskMemory • Beta 验收与发布

合入 main 会触发官网部署。不会部署 Cloud Run、配置 Stripe、生成签名安装包或发布 Mac 应用。发布前先在独立预发布环境运行以下步骤。

## 1. 先验证服务器

在仓库根目录安装桌面和测试依赖。测试用临时库，不加载生产环境配置。

```powershell
python -m pip install -r requirements.txt fastapi httpx
python -m pytest -q -rs
python -m pytest -q server/tests/test_billing.py
```

确认后端用例实际执行。只安装桌面依赖时后端测试可能因缺少 FastAPI 被跳过。SQLite 测试会验证同一订单的并发发送和进程重启。仍需在隔离的 Firestore 项目上验证跨实例去重。

## 2. 创建隔离的 Stripe 沙盒

1. 使用独立的 Stripe 沙盒、测试邮箱、临时 Firestore 项目、独立的 relay 和 Webhook secret。不要让正式站点指向测试数据库。测试客户端使用独立的 DESKMEMORY_HOME，核实 settings.json 的 ai_relay_url 和实际登录服务器。不要贴出任何密钥或完整付款链接。
2. 创建美元月付订阅 Pro 16.99、Max 100，年付订阅 Pro 179.88、Max 1068。年付每年一次扣款，点数按月更新。点数包为一次性商品 5 和 20 美元。各建一个 Payment Link，在订阅管理门户配置可切换的价格。
3. 参见 [配置样例](../server/env.example.yaml)。把测试链接 URL 填入 RELAY_CHECKOUT_URL、RELAY_MAX_URL、RELAY_PRO_YEAR_URL、RELAY_MAX_YEAR_URL 和 RELAY_CREDIT_LINKS。用 RELAY_STRIPE_LINKS 将六个 plink_ ID 分别对应 pro、max、pro_year、max_year、credits:3000、credits:13000。启用该映射后，漏配链接不会到账。
4. 另建仅首笔减 8 美元的固定金额 Coupon，限定 Pro 月付。用 RELAY_INTRO_COUPON 填 coupon ID，RELAY_PRO_PRICE_ID 填正常月付 16.99 的 price ID。首月 8.99 只对该账号首次订阅 Pro 月付开放，之后 16.99。已订阅过、年付、Max 及已选手动码的购买不叠加。未配置时首月专用入口不会启用。设好 RELAY_CHECKOUT_SUCCESS 和 RELAY_PORTAL_RETURN。
5. 将测试通知发往预发布服务的 /v1/stripe/webhook。订阅 checkout.session.completed、checkout.session.async_payment_succeeded、checkout.session.async_payment_failed、invoice.paid、customer.subscription.updated、customer.subscription.deleted、charge.refunded、charge.dispute.created、charge.dispute.closed。注意部署前已结算的订单没有新的去重记录。先核对历史订单，禁止把历史成功单整批重放到正式环境。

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
| 首月 | 真实测试号 A 不填优惠码，选 Pro 月付 | 首期税前 8.99，次期恢复 16.99。取消后再购不可再次领取 |
| 八折 | 新账号 B 在订阅页输入 BETA20，点使用，打开 Pro 月付 | 原价 16.99，税前 13.59，不与首月优惠叠加。沙盒用 4242 4242 4242 4242、未来日期和测试 CVC。发票、套餐和到期日一致 |
| 全免 | 新账号 C 使用 BETA100，走原始链接 | 应付 0，检查是否需要银行卡。完成后收到 no_payment_required 且金额为 0，只开通一次。另一个用户再次兑换失败 |
| 失效 | 停用或耗尽优惠，尝试过期码，下单前撤销 | 最终金额重新确认，取消后无新增权益 |
| 年付 | 两个新测试号分别点 Pro 和 Max 年付 | 确认页与结账页同价，年付到期日正确，点数按月刷新。取消不抹掉当期余额 |
| 重投 | 购买一笔 5 美元点数包，重发同一测试通知，重启服务再重发 | 总共只增加 3000，核对会话、发票、事件与余额。另购第二笔应再加 3000 |
| 未付款 | 模拟 unpaid，随后分别模拟延迟失败和成功 | 未付或延迟失败不发权益；延迟成功只发一次 |
| 收尾 | 用测试时钟或测试订阅推进续费，测试拒付、退款和门户升级 | 对账后再开放收费。人工核实历史重复发放、异常退款和漏发队列 |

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
- ⌥⇧S 截图。第一次单击选择窗口或屏幕，出现工具栏，再单击复制。检查框选、画笔、马赛克、中英文、⌘Z、⌘S、截图库与 OCR。单次手动截图限前台所在屏幕。
- 菜单栏打开剪贴板并主动启用。测试文本、图、文件、置顶、搜索、删除、清空、锁定和暂停。⌥⇧V 开关面板，⌥⇧1–9 按顺序使用。不给辅助功能权限时仅复制，手动 ⌘V。授权后在文本编辑器验证，切换焦点不能误粘贴。验证剪贴板历史默认不进入 AI。
- ⌥⇧M 呼出搜索，⌃⌥P 暂停与恢复。测试快捷键冲突、关闭主窗口保留面板、重复启动、登录项、提醒、浅深色与三种语言。
- 用隔离的测试数据检查加密数据库、钥匙串拒绝、重启、恢复、Drive、问答与聊天。勿连接生产账户。测试结束后关闭登录项并从菜单栏退出。
- 本机打包需先在虚拟环境安装 `python -m pip install 'pyinstaller>=6.10'`，再运行 `bash packaging/macos/build.sh`。在 dist/mac-架构 下解压开发包，验证启动与授权；分别在 Apple Silicon 和 Intel 上构建测试。仅限本机临时签名，未公证，不能公开分发。发布前需稳定签名、独立更新源、升级测试和公证。
