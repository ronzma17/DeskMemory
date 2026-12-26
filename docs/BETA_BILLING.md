# DeskMemory Beta · 第 3 步补测

只操作 Google 个人账号 `ronzma17@gmail.com` 的 `deskmemory-beta`，以及 Stripe 的 **DeskMemory Beta** 沙盒。不要操作正式 relay。脚本固定访问 Beta，使用 `qa-随机值@example.invalid`，不需要新的 Google 测试用户。所有密钥由 Ron 在本机输入，勿粘进聊天、命令行、录屏或日志。

## 1 · 本地回归

在仓库根目录、原测试环境运行。脚本本身只使用 Python 3.10+ 标准库。测试还需要原有项目依赖、pytest、FastAPI、httpx。

```powershell
python -m pytest -q server/tests
python -m pytest -q server/tests/test_beta_billing.py
```

第二条涵盖签名脚本、本地并发、UTC 跨月、延迟付款、发票重放、争议和退款。Stripe 查询使用模拟响应，不会发出真实扣款请求。

## 2 · 部署 Beta

在 [Cloud Run](https://console.cloud.google.com/run?project=deskmemory-beta) 核实服务名、区域、个人账号与测试数据库。确认 USAGE_BACKEND 为 firestore，计费密钥只指向沙盒。保持现有变量和密钥不变。只从包含 Dockerfile 和 relay.py 的 **server 目录** 部署。

```powershell
Set-Location E:\Others\DeskMemoryProject\deskmemory\server
gcloud run deploy screenmemory-relay-beta --source . --region us-west1 --project deskmemory-beta --account ronzma17@gmail.com
```

核对新 revision 已就绪且获取全部 Beta 流量。在 Cloud Run 的日志中排除导入错误和 503。若只是跑合成的续费、延迟付款和去重测试，原本已有相应处理程序。争议处理和新发票检查要部署本次代码才能验证。

## 3 · Stripe 事件清单

到 [Stripe](https://dashboard.stripe.com/) 选 **DeskMemory Beta → Workbench → Webhooks**。检查目标为 `screenmemory-relay-beta-379240582992.us-west1.run.app/v1/stripe/webhook`，对照下列 13 项，缺少的补上。手工脚本直接请求 relay，不会出现在 Stripe 的事件列表中。

- checkout.session.completed
- checkout.session.async_payment_succeeded
- checkout.session.async_payment_failed
- invoice.paid
- invoice.payment_failed
- invoice.payment_action_required
- invoice.voided
- customer.subscription.pending_update_expired
- customer.subscription.updated
- customer.subscription.deleted
- charge.refunded
- charge.dispute.created
- charge.dispute.closed

若需测试年付续费提醒，另加 `invoice.upcoming`。在沙盒按 [订阅验收表](BETA.md) 逐一核对付款、发票、套餐和到期日。请勿在 Live 或正式服务运行这些测试。

Stripe 测试时钟只会推进 Stripe 侧的时间。服务端使用当前时间验证报价和处理未来账期。Webhook 返回 200 只表示收到了事件。若切换日期尚未到达，核对服务端的预约状态，并将到期切换列为待实测。

### 只读核账

- 先确认沙盒名称和 `livemode=false`。按 Stripe 的[测试订阅保留规则](https://support.stripe.com/questions/data-retention-policy-for-test-subscriptions)，测试订阅通常在创建 90 天后自动取消。单独核对 Dashboard 的 **Test auto-cancellation**、订阅的 `cancel_at`、`cancel_at_period_end` 和 `schedule`。不要为核账更改这些设置。
- Max 预约降级时，核实 Schedule 的 `end_behavior=release`，Max 阶段结束时间、Pro 阶段开始时间和 Firestore 账号中的 `next_plan.at` 应一致。取消预约后须确认 Schedule 已释放、Max 仍有效、没有新扣款。降级实际生效后，再测一次 Pro 升级报价和期末停止续费。
- 核对已付发票的服务期和账号的 `paid_invoice`、`invoice_start`、`invoice_end`。以 UTC 时间戳比较。正常付费账号的 `until` 含 24 小时宽限，实际账期以 `invoice_end` 为准。首次结算后若该值仍为 0，需排查两类事件的投递与匹配，不能只看套餐名称。
- 按 [Pro 年付升级验收表](BETA.md#pro-年付升级的抵扣验收) 核对报价、发票明细和 [Stripe 客户账单余额](https://docs.stripe.com/billing/customer/balance)。例如年费 204 美元，首月升 Max 月付，在无税、无原余额时应有一笔 100 美元的 Max 费用和一笔 −187 美元的抵扣。核对发票 `total=-8700`、`amount_due=0`、`ending_balance=-8700`（美分）及 `status=paid`。余下 87 美元用于抵扣后续账单，不退回银行卡，也不增加 DeskMemory 点数。重复投递后余额与账期均不变。
- 在 Beta Firestore 的 `usage` 集合按 `user` 精确匹配登录邮箱（小写，保留加号后缀），查看 `day` 为 `credits-bought` 和 `credits-used` 的两条数据。加购余额为 `max(0, bought.n - used.n)`，缺少已用记录按 0 处理。与本人 `/v1/me` 的 `credits` 交叉核对。`credits_last` 只表示时间。核对每个已付点数包在 `fulfilled` 中各有一条对应的 Checkout 凭据，另查退款和争议调整。零初始余额且无消费、退款或冻结时，5 美元和 20 美元两包合计 10,000 点。
- 只汇报账号代称、金额、账期、余额与核对结果。不要转发密钥、验证码、凭据 ID 或完整支付链接。

## 4 · 签名测试与跨实例去重

Google Cloud CLI 需已登录个人账号，能读取 Beta Firestore 和 Cloud Logging。使用普通 PowerShell 窗口，关闭终端转录，在 server 目录运行。

```powershell
python .\tools\beta_billing.py
```

看到隐藏输入提示后，只在本机输入该 Beta webhook 的签名密钥。脚本不接收命令行密钥，使用 gcloud 个人账号短期访问令牌读取测试记录，不打印令牌。没有 Stripe API 调用，不会在 Stripe 生成真实订单。每次运行都会在 Beta Firestore 留下隔离的合成账号、客户映射、用量和去重凭据。不要在正式数据库运行。

| 输出 | 通过标准 |
| --- | --- |
| Unpaid / failed / delayed subscription | 未付或失败时没有发放记录。另一笔订单延迟成功后有 Pro |
| First invoice before paid checkout | 首张已付发票先到不会单独开通会员。已付 Checkout 到达后，不等重试即可核对准确账期。续费后重放首张发票，账期保持不变 |
| Renewal + replay | 到期日等于模拟账期结束后 24 小时。重复通知没有额外延长 |
| 12 concurrent deliveries | 失败点数包没有入账。另一笔 12 次并发中仅一次成功，其余 11 次已处理。余额 3000 且存在对应凭据 |
| Distinct Cloud Run instances | 同一个 dmqa 标识的成功投递至少落在两个不同的 labels.instanceId |

退出码 0 表示上述检查全部通过。2 表示去重结果正确，但日志未能证明两个实例。其他非零值需要排查。出现 400 时核对签名密钥和本机时间。403 先检查请求目标、个人账号及读取权限。不要关闭鉴权。

在 [Logs Explorer](https://console.cloud.google.com/logs/query?project=deskmemory-beta) 粘贴脚本输出的过滤条件，选择最近 30 分钟。展开 HTTP 200 请求，比较 labels.instanceId。只看到一个时，先等日志入库。仍只有一个时记录 Beta 的原始设置，仅在 Beta 将每实例并发设为 1、允许至少两个实例，必要时临时预热 2 个，重新运行。验证后恢复原设置以免持续产生费用。没有两个不同的实例 ID 就不签字。若命中多个 revision，也记录 revision 名称。

此测试证明同一订单的多实例投递结果，不能证明所有请求精确同时进入事务。需要单独验证重启后的情况时，在 Stripe 沙盒同一笔真实点数包详情重发原事件，核对原余额不变。不要整批重放历史订单。

## 5 · 争议实测

1. 进入 Beta，记录测试账号的套餐、订阅、原到期日、加购余额和月度已用点数。不要使用有其他测试依赖的订阅。
2. 已付费的账号购买一个 5 美元点数包，Stripe 沙盒测试卡用 4061 2199 4639 3810，未来日期，任意有效格式的 CVC。在 Workbench 核对成功事件及随后的 charge.dispute.created。先入账 2000，再冻结相应未用余额。月度额度不变。模拟事件过快时可能需要等重投。
3. 在 Stripe 沙盒争议详情提交测试证据 winning_evidence。核对 charge.dispute.closed 和实际余额，只有先前冻结的部分应返还，再重发不能再加。另建一单使用 losing_evidence，败诉不返还也不二次扣除。
4. 在无有效订阅的测试账号重复月付测试，记录最新发票。当前发票争议时，/v1/me 返回 free 和 dispute；胜诉恢复原套餐剩余期限，已取消或过期的不恢复。败诉不恢复该发票对应的权限。下一期正常付款可以重新生效。旧账单不得冻结新账期。未确认结果前不要因看到 Free 就重新购买。
5. 在 [Firestore](https://console.cloud.google.com/firestore/databases?project=deskmemory-beta) 核对 accounts 中的 invoice_disputes 或 pack_adjustments，以及 fulfilled 中的处理凭据。按同一个争议 ID 比较，不要只看 HTTP 200。未知关联、未到账、重复或 503 要核对响应。原订单尚未入账时，检查原事件成功后再重投争议事件。

该策略只调整 DeskMemory 权益，不会自动退钱、撤销银行争议或取消 Stripe 自动续费。普通查询类 warning 不冻结。订阅争议即使是部分金额也暂停整个受影响账期的会员权限。点数包按争议金额比例计算，最多冻结当时加购余额。余额是合并计算的，不追踪每一笔点数的消耗来源。

## 6 · 点数周期和单用户成本

- 每个订阅月的点数：Pro 10,000 点。Max 有每月 100、200、500 美元三档，点数是 Pro 的 5、10、25 倍，即 50,000、100,000、250,000 点。月付按已付账期发放，年付每次缴费对应 12 份月额度。均以 Stripe 订阅周期的 UTC 起始日期和时刻为准。短月取月底，之后恢复原订阅日。未用的套餐点数不结转，另购点数不受重置影响。
- 一个订阅月的点数再分成几期，每期单独限额、单独重置：Pro 每周一期，共 4 期，每期 2,500 点；Max 100 和 200 每两周一期，共 2 期，每期 25,000 和 50,000 点；Max 500 整月一期。最后一期用到下个订阅月开始，Pro 是 7 到 10 天，所以一个月发出的点数不会超过上面的数。天数写在 `server/relay.py` 的 `CREDIT_DAYS`。第一期的用量记在 `cycle-…-<月>`，后面几期记在 `cycle-…-<月>.<期>`。`/v1/me` 的 `points_limit`、`points_used`、`resets_at` 都是当前这一期的，`points_days` 是 7、14 或空（整月），`per` 仍是 `month`，旧客户端照常显示。费用告警仍按整个订阅月计算。
- 分期只对账号里 `credit_version` 为 2 的会员生效，新订阅、换套餐、改付费周期时写入。此前的会员按原套餐原周期续费时，仍是整月一份，其中 Max 还是每月 60,000 点（`OLD_MAX_POINTS`）。整月一份的会员升档时，新套餐的第一个月也按整月发放（`credit_carry.whole`），否则之前用掉的点数可能把第一期全部扣完。
- 1.0.7 和更早的 App 写的是整月一份，Max 每月 60,000 点。在那里买或换的 Pro 和 Max 就按那样给（`credit_version` 为 1），之后和此前的会员一样。新 App 在付款链接的 `client_reference_id` 前面加 `v2-`，换套餐时多发 `parts`，服务器看到才按期发放（`SHOWS_PARTS`）。Max 200、500 和 20 美元的 Pro 只在新 App 里卖，一律按期发放。已经按期发放的会员在旧 App 里换套餐，还是按期。iPhone 测试版的付款页不写点数，也没有这个标记，开放付款前要补上。
- 首次 Checkout 临时额度和首张已付发票共用一份用量。月付续费前的宽限期不发下一份。即时升档（Pro 升 Max，或 Max 升到更大的一档）沿用当期已用点数，下一次重置按新周期；降档等新账期付款生效。Max 200 和 500 月付改年付也沿用当期已用点数。任何一档从年付改回月付，以及随后再改成年付，都沿用已用点数（`credit_carry.back`），来回切换拿不到新的一份。当期指升档时所在的那一期，前几期用掉的不算。旧账号迁移沿用当前订期覆盖的最近一个有用量的 UTC 月，旧账没有逐笔时间戳，不能精确拆分。用量统计里的 Token 和费用趋势仍按 UTC 自然月展示。
- Stripe 的订阅有两种计费方式，`billing_mode` 是 `classic` 或 `flexible`，较新的账号默认是后者，服务器两种都认。它们有两处不同。一是在 Stripe 页面上月付改年付：`classic` 从当天起算一整年，`flexible` 默认保留原来的续费日，只收到那天为止的钱，发票行标着 `proration`，金额不是整年的价格。服务器按价格 ID 认出这一年（`_priced`），之后升级抵扣和删号退款按实际付过的那一段算（`_year_start`）。门户的 `billing_cycle_anchor` 设成 `now` 后，两种都从当天起算一整年，`stripe_plans` 会设好。二是在 Stripe 页面上关掉续费：`classic` 设 `cancel_at_period_end`，`flexible` 只设 `cancel_at`。
- Pro 有两套价格，权益一样。现在卖的是每月 20 或每年 204 美元，商品名 `pro20`、`pro20_year`。原来的 16.99 和 179.88 美元叫 `pro`、`pro_year`，留给老会员续费和月付年付互换，也留给 1.0.7 和更早的 App。账号的 `product` 记着付的是哪个，没有就是原价。同一个会员从 Max 降回 Pro 时用现在的价格。
- 三档的 `plan` 都是 `max`，账号里另有 `max_size`（100、200、500，没有就是 100）。倍数和整理次数写在 `server/relay.py` 的 `MAX_SIZES`，重置天数写在 `CREDIT_DAYS`，价格写在 `SOLD`，网页和 App 的卡片写在 `site/plans.js`，邮件写在 `server/mail.py`，AI 介绍产品用的资料写在 `server/memory_scope.py` 的 `PLANS_ON_SALE`（服务器上还没有新价格的付款链接时，AI 按 `PLANS_BEFORE` 说原来的价格），具体点数写在 `site/terms.html`，改动时一起改。年付的卡片显示折合每月多少、省百分之几和一次付的总价，百分比由 `site/plans.js` 从价格算出，向下取整。`PLANS_ON_SALE` 里的折合月价和百分比是直接写的，要一起改。卖出 200、500 或 20 美元的 Pro 以后，不要退回不认识它们的旧版本。旧版会忽略它们的续费发票，到期后停掉会员，Max 的点数也按 100 那一档计算。
- 首次生产灰度在旧版仍处理请求时沿用自然月。用 `python tools/deploy_relay.py --expect "$REVISION" --credit-cycles-from "$CUTOVER"` 设统一切换时刻。`CUTOVER` 为 Unix 秒，预留至少一小时，并避开 UTC 月初与订阅集中续费时间。提前让新版本通过灰度并接收全部流量，确认旧请求已完成。若不能按时完成，在切换前退回旧版并确认流量。已切换后不要直接退到只认识自然月的版本。后续部署沿用原值，不再延后。未设置时新代码立即使用订阅周期，适合独立 Beta。
- 自动整理先在用户本地日期内预留费用，再按实际使用量结算。新礼包、Pro、Max 的上限分别为每天 2、6、12 次，费用上限为 0.01、0.04、0.08 美元。Max 200 和 500 分别是 Max 100 的 2 倍和 4 倍，即 24、48 次，0.16、0.32 美元。日记、周报、待办共用上限，任一额度用尽即停。413 表示输入过大，429 表示今日剩余额度不足或已达次数上限。已产生的截断输出计入成本，不占一次成功整理。加购点数不会解锁整理。
- 已领取的礼包和原档原周期续费保持原有上限，默认分别为每天 8、30、50 次和 0.04、0.15、0.25 美元。新订阅、重新订阅或付费切换档位及周期后适用新上限。部署时保留原 `RELAY_DIARY_PRO_USD`、`RELAY_DIARY_MAX_USD`、`RELAY_DIARY_WELCOME_USD`，更低的环境上限仍对所有人有效。官网和桌面端共用 `site/plans.js`。切换前核对新旧方案的三语文案，客户端显示个人额度时以 `/me` 为准。单独部署 Beta 时不要发布官网。
- 问答和联网使用点数。余额不足时服务端返回 HTTP 429 和 `required_points`，本步骤不部分扣费。已生成的结果以加密凭据交还客户端，同账号、同接口可在 35 天内取回。取回时按当时可用的点数结算一次。未生成的步骤保留请求进度。手动恢复前应再次读取真实账号余额，余额不足或无法核实时不允许继续。桌面端退出账号、删除聊天或清除数据会清除相应进度，手机仅在本次会话保留。
- 在 `deskmemory-beta` 从上一版 `dm-7db6c9a23-d1b1ac` 切换时运行 `python3 -m tools.check_beta_pause --deploy "$SHA"`，使用完整提交号。脚本检查准备状态、按版本保留整理权益、19 点不能联网、0 点无法问答、聊天更正和模拟加购到账。使用临时合成账号，结束后清理。不触发真实支付或付费搜索。另用 `python -m pytest -q server/tests/test_resume_points.py server/tests/test_diary_terms.py tests/test_credit_resume.py tests/test_credit_pause_ui.py` 验证并发结算、恢复和按钮状态，浏览器测试需可用的 Chromium。
- 订阅用户的 AI 估算成本达到本期预计净收入时，在日志中记录 `subscription_cost_threshold` 并用 Resend 发送脱敏通知。显式配置 `RELAY_COST_ALERT_TO` 和现有 `RELAY_MAIL_KEY`。如未指定地址，优先取唯一管理员，否则取 `RELAY_BILLING_TO`。在管理员用户搜索中输入邮件里的用户代号。成功后同用户同周期不再通知，失败后等待五分钟，下次新增订阅成本时重试。告警不影响会员权限。
- 统计覆盖问答、联网、会员推荐及整理，剔除加购点数承担的比例。按收据折扣、年费按月分摊、美国境内卡加 Billing 标准费率估算。缺收据用标价。监测从新代码开始记账，不回填旧费用。未计入主机、税费差异和所有退款调整，搜索费用也可能与供应商账单有差异。
- 本地运行 `python -m pytest -q server/tests/test_credit_cycle.py server/tests/test_cost_alerts.py server/tests/test_cost_controls.py tests/test_relay_rollout.py`。用模拟时间验证跨月、闰年和续费，不要修改运行中服务的时钟。Beta 实测使用独立的沙盒账号，确认 `/v1/me` 的 `resets_at` 和 `diary_budget_reached`，验证低余额不会影响本地搜索，告警送达且不重复。不要拿真实订户做阈值测试。

## 7 · 点数加购审核

在 Beta 使用独立的测试账号。两笔不同点数订单在最近 90 天内均被裁定商家败诉时，更新后的桌面端暂停打开新的点数付款页。仅按有结案时间的订单计数。同一订单多个争议只算一次。退款、待处理、胜诉及订阅争议不计入此门槛。该标记供人工复核，不代表已确认欺诈。

- 从 Stripe Charge 匹配账号的 `pack_adjustments`。核对 `paid_minor`（最小货币单位）、`currency`、`pack_points`、`taken`、`refund` 及各争议的 `reason`、`amount_minor`、`opened_at`、`closed_at`。时间为 Unix 秒。`unrecovered_points` 表示应扣和实际扣回的差额。点数共用余额，不能据此断言某笔订单消费了多少。后续加购不会追扣差额。
- 在第二笔败诉前打开订阅页，结案后尝试从旧页面加购。应提示联系支持，不打开 Stripe。刷新后仍可使用已有点数、管理订阅和取消续费。检查 Windows 和 macOS 两端。
- 审核通过后，由获授权的管理员仅将相应 `pack_adjustments[charge].cases[dispute].review_cleared` 设为布尔值 true，保留结果和账本。不得覆写整个账号。刷新后，若计入的订单少于两笔，恢复加购。旧记录超出时间窗口也会自动移出计数。
- 旧版客户端、已打开的结账页和共享 Payment Link 仍可能产生付款。正常履行已付款订单。该检查不阻断 Stripe 侧交易，也不会自动提交争议证据。

## 8 · 自动加购点数

付费会员可以在订阅页打开。点数低于自己选的最低余额，或不够完成一个回答时，服务器用订阅的付款方式买一个点数包，价格是平时的六折（`server/relay.py` 的 `RELOAD_PACKS`）。

- `RELAY_CREDIT_RELOAD` 为 `on` 才提供，`RELAY_STRIPE_SETUP` 里已经带着。要停下时，在 Cloud Run 单独加一个 `RELAY_CREDIT_RELOAD`，值填 `off`，立刻对所有人停止扣款，已经打开的人也一样，他们的选择会保留。不需要新的价格、付款链接或 Webhook 事件。Beta 的 readiness 页用 `reload` 显示是否生效。
- 如果服务器的 Stripe 密钥是受限密钥（`rk_` 开头），自动加购要多给它 PaymentIntents 的写入权限和 PaymentMethods 的读取权限。服务器用到的全部权限写在 `server/tools/stripe_plans.py` 的 `SERVER_MAY`，服务器多用一种时那里也要加。`python3 -m server.tools.stripe_plans live --facts` 会逐项试一遍，列出缺的，不改动任何东西。沙盒的密钥通常没有限制，所以缺权限只会在正式账号里出错。
- 账号的 `reload` 记着会员同意的内容（`points`、`cents`、`below`、`cap`，最近 20 次在 `agreed`）、本月花费（`month`、`spent`）、上次加购（`last`）和正在进行的一笔（`job`）。每次先建一笔未确认的 PaymentIntent，把编号记到 `job.pay`，再确认扣款。Stripe 的回复丢失时，下一次提问或刷新账号会先查这一笔的结果，不会另建一笔。到账凭据用 PaymentIntent 的编号记在 `fulfilled`。
- 付款失败、付款争议、取消续费、订阅结束时自动关闭，`off` 记着原因。换成另一份订阅后要重新打开。退款和争议按 `metadata.dm_reload` 认出这笔付款，和点数包一样扣回点数。
- 删除账号前会先处理完正在进行的一笔。结果查不到时返回 409，不删除。

在沙盒用独立的测试会员试，卡号见 [Stripe 测试卡](https://docs.stripe.com/testing)：

1. 用 4242 4242 4242 4242 订阅 Pro。在订阅页打开自动加购，选 2,000 点（$3）、最低余额 500 点、每月上限 $6。核对收到的邮件和页面上的内容。
2. 提问，直到剩余点数少于 500。Stripe 里应只有一笔 3 美元的付款，余额加 2,000 点，应用显示提示。继续用到第三次低于 500，不应再扣款，页面显示已到每月上限。
3. 关闭后再用到低于 500，不应扣款。重新打开时如果已经低于 500，应马上买一次。
4. 在「管理订阅」把付款方式换成 4000 0000 0000 0341（能绑定，扣款会失败）。再用到低于 500，应自动关闭，收到邮件，页面写明原因，之后不再尝试。
5. 换回正常的卡，重新打开并买一次。在 Stripe 退这笔的一半，点数应扣回一半（最多扣到 0）。
6. 取消续费，自动加购应一起关闭。

本地运行 `python -m pytest -q server/tests/test_reload.py tests/test_reload_ui.py`。Stripe 用替身，不产生扣款。

## 9 · 免费重置

买 Pro 或 Max，或升级到更高的套餐时，账号得到一次免费重置，三个月内有效，会员自己选时间用（`POST /v1/credits/reset`）。续费、降档、改年付、加购点数和 0 元订阅不送。

- 账号的 `reset` 里，`until` 是最后期限，用过后还有 `used_at`、`period`（用在哪一期）和 `points`（补回多少）。空的 `reset` 表示这个账号删除前已经得到过，记号留在 `gone:` 记录里。
- 不减少已用的计数。用过之后，这一期的上限加上 `points`，会员看到的已用点数减去 `points`，所以成本统计和成本提醒邮件仍按实际用量。下次重置的日期不变，下一期恢复正常。
- 最多补回一期的量：Pro 一周，Max 5 倍和 10 倍两周。Max 25 倍按整月算，补回半个月（`plan_of` 里的 `reset_most`）。
- 应用把窗口里显示的点数一起发来。能补回的比它少（比如新的一周刚开始）时返回 409，不会用掉。重复点击或回复丢失时，再点一次会得到同样的结果。

在沙盒试：

1. 用新的测试会员订阅 Pro。订阅页应出现「免费重置」，写着三个月后的日期。没用过点数时没有按钮。
2. 提问几次后点「使用」，核对窗口里的点数和下次重置日期。确认后已用点数回到 0，这一栏消失。
3. 取消后重新订阅，或升级到 Max，都不应再出现。
4. 用另一个没有免费重置的老会员升级到 Max 10 倍，应得到一次。

本地运行 `python -m pytest -q server/tests/test_free_reset.py tests/test_reset_ui.py`。
