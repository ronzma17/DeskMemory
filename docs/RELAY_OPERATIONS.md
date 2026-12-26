# DeskMemory 服务维护和灰度发布

正式服日常发布使用 `tools/deploy_relay.py`。iPhone 登录专用脚本也复用同一流程。不要用控制台一键切换到最新版本。正常发布无需开启维护。以下命令从干净的仓库根目录在 Cloud Shell 运行。操作前核对当前 Google 账号和目标环境。

## 一次性配置告警

在 Cloud Monitoring 建立并验证通知渠道，选择有人值守的邮箱。在对应项目的 Monitoring 中找到渠道数字 ID。先在 Beta 安装策略并用模拟故障验证收到告警和恢复通知。正式环境单独配置。

```bash
python3 tools/relay_ops.py beta install-alert "$BETA_CHANNEL_ID"
python3 tools/relay_ops.py production install-alert "$PRODUCTION_CHANNEL_ID"
```

策略每分钟评估最近五分钟的 Cloud Run 请求，至少三次 5xx 且占比达到 5% 时触发。指标有采集延迟。渠道必须属于对应项目。安装脚本不会覆盖同名策略。持续告警独立于发布终端，覆盖整个服务，包括探测流量。无请求、客户端断网和 200 响应里的业务错误需要单独排查。

## 分功能维护

先部署支持这些开关的版本，确认所有提供流量的版本都支持。Cloud Run 和操作员要使用同一项目的默认 Firestore 数据库。operations/maintenance 仅供受信任的服务端和运维人员使用，禁止客户端写入。操作员需有该文档的读写权限。脚本仅更新指定字段。支持 ai、signup、billing，可同时指定多项。

```bash
python3 tools/relay_ops.py beta pause ai
python3 tools/relay_ops.py beta pause billing signup --minutes 10
python3 tools/relay_ops.py beta resume ai billing signup
```

正式环境将 beta 换为 production。默认预计 5 分钟。重复 pause 可以调整预计时间。确认服务恢复后必须执行 resume。超过预计时间会提示用户一分钟后再试，功能继续暂停。缓存约 10 秒，操作前后查 GET /v1/maintenance 核实状态，等待在途请求完成。数据库读取失败时旧实例保留上次状态，新实例拒绝相关操作。此开关不提供数据库写入隔离。

- ai 暂停云端 AI 请求，保留本地搜索和录制。
- signup 暂停新注册，保留已有账号登录和密码重置。
- billing 暂停新购、优惠码验证及套餐变更，保留管理、取消续费和 Stripe 回调。旧客户端缓存、已打开的 Checkout 和外部 Stripe Payment Links 可能仍能付款。需要全面暂停收款时还需在 Stripe 独立处理。

## 每天的邮件上限

一天（UTC）里发出的邮件到了上限，注册和找回密码的验证码就停发，UTC 0 点恢复。Google 登录、已登录用户的验证码和会员邮件照常。环境变量 `RELAY_MAIL_DAILY` 可以改上限，0 表示不设上限。没有设时，Resend 免费版是 90 封，付费版是 1,000 封。同一个网络地址在 24 小时里最多要 20 封，IPv6 按 /56 网段计算。

到上限的八成时和到上限时，各给运营者发一封邮件，每天最多各一次。收件人和成本提醒相同：`RELAY_COST_ALERT_TO`，没有设时是唯一的管理员或 `RELAY_BILLING_TO`。

## 新人礼包的提醒

一天（UTC）里领取的新人礼包到了 `RELAY_GIFT_ALERT` 个（默认 30，0 表示不提醒），给同一个收件人发一封邮件。领取本身不受影响。`RELAY_FREE_DAILY_USD` 是所有免费用户一天的 AI 费用总上限，`RELAY_WELCOME_PER_IP_DAY` 是同一个网络一天最多领的个数，IPv6 按 /56 网段计算。

## 正式发布

1. 在 Beta 验证同一提交的注册、登录、AI、支付沙盒和维护提示。确认旧版读写兼容。数据库先做可兼容扩展，待旧版退出后再清理。回滚不会撤销已完成的付款或数据写入。
2. 检查告警渠道、Cloud Run 权限、请求日志权限、当前唯一承接全部流量的版本名。保持发布终端运行。一次只允许一位操作员发布。
3. 运行下方命令，脚本从 Git HEAD 的服务端文件构建 0% 候选版本，保留服务端现有环境变量和密钥。需要调整配置时应单独验证，避免直接全量切换。

```bash
python3 tools/deploy_relay.py --expect "$CURRENT_REVISION"
```

4. 核对输出的候选版本以及应急回滚命令。检查通过后输入 YES。按 5%、25%、100% 依次放量，每阶段至少观察 5 分钟。每轮检查 Google 登录配置、维护状态、后台页面和未登录保护，按版本读取本阶段最新最多 5,000 条请求日志。发布探针不计入用户错误率。没有真实流量时只验证探测和日志可用性，低流量下应额外做人工验证。
5. 三次连续候选探测失败、公共地址检查失败、日志不可用、候选版本 5xx 达到上述阈值或收到可捕获中断时，脚本检查流量归属并尝试恢复旧版 100%。如果其他人改变了版本或流量，脚本停止自动写入。发布后核实版本和告警状态。常态告警不会自动切换线上版本。

如果终端被强制结束、断电或权限失效，自动回滚无法保证执行。立即在 Cloud Run 核对流量，必要时使用脚本打印的应急命令。确认旧版恢复后检查失败候选并清理废弃标签。旧版仍有 100% 流量时，可用 --resume TAG REVISION 继续检查同一候选，或用 --replace-staged REVISION 明确指定要替换的闲置最新版本。不要对已承接部分流量的候选执行 resume。
