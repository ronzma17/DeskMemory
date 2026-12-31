// Shared public pricing and desktop subscription UI. Only trusted, static translations contain markup.
const DeskPlans = (() => {
  // What Pro costs a month, a year and a year per month. The app gives its own when the member keeps an earlier price.
  const pro = {id: "pro20", month: "$20", year: "$204", each: "$17"};
  // The first month of Pro with a friend's invite code, and what the friend gets for it. server/relay.py has the rules.
  const invited = "$2";
  const inviteSteps = [1, 2, 3, 4, 5];
  // What Max comes in: times Pro's Credits, AI updates a day, the days until its Credits reset (null: a month),
  // and the price a month, a year and a year per month. The app shows the sizes its server sells, the website
  // all of these. Pro's Credits reset every week.
  const sizes = [
    {id: 100, times: 5, updates: 12, days: 14, month: "$100", year: "$1,068", each: "$89"},
    {id: 200, times: 10, updates: 24, days: 14, month: "$200", year: "$2,136", each: "$178"},
    {id: 500, times: 25, updates: 48, days: null, month: "$500", year: "$5,340", each: "$445"}
  ];
  // How much less a year costs than twelve single months, in percent. Rounded down, so it never promises too much.
  const saving = plan => {
    const [month, year] = [plan.month, plan.year].map(price => Math.round(price.replace(/[$,]/g, "") * 100));
    return Math.floor(100 - year * 100 / (month * 12));
  };
  // What half of a month of Max saves
  const half = size => "$" + (size.month.replace(/[$,]/g, "") / 2).toLocaleString("en-US");
  const en = {
    title: "Your PC <mark>remembers</mark>. AI sorts it out.",
    sub: "Search locally for free. Try AI with your welcome gift, then choose the plan that fits.",
    cycle: "Billing cycle",
    monthly: "Monthly",
    annual: "Yearly",
    off: "{0}% off",
    offMost: "Up to {0}% off",
    recommend: "✦ For everyday work",
    free: "Free",
    taglines: ["A few words bring it all back.", "Ask as you go. Get a weekly draft.", "Stronger AI for tougher questions."],
    permanent: "Free forever",
    per: "/ month",
    first: "first month",
    was: "Regular price",
    freeNote: "Unlimited recording and local search. No card needed.",
    offer: "First month {price}, then {regular}/month until canceled. Good until {date}.",
    monthlyNote: "Renews monthly until you cancel. Cancel anytime.",
    annualNote: "Billed at {0} once a year. Renews yearly until you cancel.",
    gift: "Welcome gift",
    webGift: { title: "Free Gift", amount: "1,000 free Credits", term: "For new users · Valid for 30 days", extra: "AI updates · Up to 2/day", stamp: "No card" },
    trial: "After 10 minutes of use, new users can claim <strong>1,000 free Credits</strong> while signed in. Enjoy your Credits, AI summaries and to-do updates for 30 days. No card needed.",
    labels: ["Explore Free", "Explore Pro", "Explore Max"],
    size: "Credits vs. Pro",
    times: "{0}×",
    list: [", ", " or "],
    resets: {7: "every week", 14: "every two weeks", month: "every month"},
    only: [" ({0})", " or "],
    compare: "Compare all features and prices",
    limits: "These limits apply to new plans and gifts. AI updates may pause earlier if you reach the daily processing budget.",
    limitsApp: " Your own limits are below, under Your plan.",
    feature: "Feature",
    benefits: [
      [
        "<b>Unlimited</b> recording and local search",
        "<b>Local keyword search in milliseconds.</b>",
        "<b>Connect more than a dozen apps</b> and try asking AI what’s in your email, Notion or GitHub.",
        "<b>Personal to-dos</b>, synced with your iPhone’s Reminders and Calendar. Try automatic progress checks with AI.",
        "Clipboard history, one-click screenshots and <b>ultra-fast file transfers</b> with iPhone",
        "Keep your records <b>encrypted</b> on your PC and back them up to your own Google Drive."
      ],
      [
        "Everything in Free, plus <b>AI chat and automatic summaries</b>",
        "<b>New Credits every week</b> for more questions and follow-ups.",
        "<b>One free reset</b> when you subscribe. Get back the Credits you’ve used, any time within 3 months.",
        "<b>Only remember the gist?</b> Ask AI to find the answer and check the screenshots and files it cites.",
        "<b>Up to 6 AI updates a day</b> for summaries, weekly reports and to-do checks. No Credits used.",
        "Unlock more Claude and Gemini models. <b>Auto</b> picks one for each question."
      ],
      [
        "Everything in <b>Pro</b>",
        "<b>{times}× the Credits of Pro</b> for longer chats, more follow-ups and deeper analysis. They reset {reset}.",
        "Exclusive <b>Claude Opus 5.6</b> and our <b>strongest analysis</b> to spot key differences across documents.",
        "<b>Up to {updates} AI updates a day</b> without using Credits.",
        "<b>Priority access</b> at busy times",
        "<b>Early access</b>: new features first, and your feedback handled first."
      ]
    ],
    rows: [
      ["Recording, local search and timeline", "Unlimited", "Unlimited", "Unlimited"],
      ["Time stats, to-dos and encrypted backups", "Included", "Included", "Included"],
      ["Ultra-fast file transfers with iPhone", "Included", "Included", "Included"],
      ["Ask AI and Chats", "1,000 free Credits · 30 days", "New Credits every week", "{times} times the Credits of Pro"],
      ["Credits reset", "—", "Every week", "{Resets}"],
      ["Free reset", "—", "1 when you subscribe", "1 when you subscribe"],
      ["AI updates", "Up to 2/day for 30 days", "Up to 6/day", "Up to {updates}/day"],
      ["Auto model selection", "Usually Haiku 5.5", "Usually Claude Sonnet 5.6", "Usually Claude Opus 5.6"],
      ["Manual selection", "Haiku 5.5, Flash-Lite and Sonnet 5.6", "Free models plus Gemini 3.8 Flash and Gemini 4 Carbon", "Pro models plus Claude Opus 5.6"],
      ["Priority access at peak times", "—", "—", "Opus is reserved for Max, so you never compete with other users for it"],
      ["Daily / weekly summaries", "Haiku for 30 days", "Flash-Lite / 3.8 Flash by default. You can switch.", "3.8 Flash for both by default. Opus available."],
      ["Monthly", "$0", "{pro}/month{friendMonth}", "{month}/month"],
      ["Yearly", "$0", "{proEach}/month ({proOff}% off), billed at {proYear} once a year", "{each}/month ({off}% off), billed at {year} once a year"]
    ],
    // Invitations: the lists and tickets of Pro and Max, then what the comparison and the gift add
    friends: {
      list: ["<b>Invite a friend and you each get a month at 90% off: only {invited}.</b> Up to 5 friends. 2 friends bring 2,000 Credits.",
        "<b>Invite 5 friends and get {save} off a month of Max.</b> 2 friends bring 2,000 Credits."],
      tickets: [
        { title: "Invite a friend", amount: "Only {invited} <s>{pro}</s>", term: "A month of Pro for each of you · Up to 5 friends in 60 days", yearly: "For monthly plans", stamp: "90% off" },
        { title: "Invite 5 friends", amount: "{save} coupon", term: "One monthly payment for Max, any size · Valid for 6 months", extra: "2,000 Credits after 2 friends", stamp: "{save} off" }],
      card: { title: "Invite a friend and you each get a month of {Pro} at 90% off: only {invited}", how: "Once your friend has paid, your next month of {Pro} is only {invited}, too.",
        soon: "Limited time", days: ["60", "days"], most: "Up to 5 friends", each: "90% off {Pro}", gets: {2: "2,000 Credits", 5: "{save} off {Max}"},
        place: "Your invite code is in the app, in Settings > Invite friends." },
      month: ". First month {invited} with a friend’s invite code",
      row: ["Invite friends", "Each friend brings a month of Pro at 90% off, only {invited}. Up to 5. 2,000 Credits after 2 friends", "Each friend brings a month at 90% off, only {invited}. Up to 5. 2,000 Credits after 2 friends", "2,000 Credits after 2 friends. After 5, {save} off one month"],
      note: "<b>Invite friends.</b> You’ll find your invite code on desktop, in Settings. Each account has 60 days to invite up to 5 friends. The 60 days begin when the app first shows them, and the app shows how many are left. A friend counts if they enter your code within those 60 days, even if they pay later. New users who enter it and start monthly Pro within 45 days of signing up pay {invited} for the first month, then {pro} a month until canceled. Once your friend has paid, you get a month of Pro at 90% off, too. Your next renewal uses it automatically, one for each month. If you don’t have a plan yet, it’s for your first month of Pro. Each reward is valid for 6 months. After that, Pro renews at the regular price. The second friend also brings 2,000 Credits. They are added automatically, valid for 60 days, and work without a plan, too. With 5 friends, you also get {save} off one month of Max, depending on the size, valid for 6 months. These offers are for monthly plans and can’t be combined with promo codes. Each person, computer and card can be a new friend once. If a friend’s first payment is refunded, the reward for it is withdrawn.",
      gift: " A friend’s invite code works together with the gift. Start monthly Pro within 45 days of signing up and the first month is {invited}."
    },
    notes: [
      "<b>Search speed.</b> A local keyword benchmark on a 113 MB database took 73 ms. Results depend on the device, data and query. Opening files, loading pages and AI responses take additional time.",
      "<b>Credits.</b> Ask AI and Chats share Credits. Usage depends on the model and how much it reads and writes. On Auto in the desktop app, a question without the web takes about 2 to 3 Credits with the gift, 10 to 35 with Pro and 15 to 80 with Max. Longer chats take more. Claude 5.6 models need desktop 1.0.7 or later. On Auto, the iPhone app and earlier versions use Haiku, Gemini 3.8 Flash or Gemini 4 Carbon. Pro Credits reset every week. Max Credits reset {resets}. On monthly and yearly plans this counts from your subscription date and time (UTC). The last week or two weeks of a month may be a few days longer, until your next monthly date. Unused plan Credits do not roll over. The exact amounts are in the Terms. Members whose Credits reset monthly keep that for as long as they renew the same plan and billing cycle.",
      "<b>Web.</b> On desktop 1.0.7 and later, the AI goes online when a question needs it. A search with usable sources costs 20 Credits, two cost 40. A web page costs 5. AI use for the answer is added. Without usable sources, only actual use is charged. Versions 1.0.2 to 1.0.6 charge 20 Credits per distinct search query, including AI use. Earlier versions use the rate shown in the app.",
      "<b>Low balance.</b> On desktop 1.0.2 and later, the current step pauses until you have enough Credits. After your Credits reset or you buy more, choose Continue once your balance is verified.",
      "<b>Free reset.</b> A new Pro or Max subscription, or an upgrade to a bigger plan, brings one free reset per account. Use it within 3 months on desktop, in Settings > Subscription. You get back the plan Credits you’ve used since the last reset, half a month’s at most. Your next reset date stays the same. Renewals and extra Credits don’t bring one.",
      "<b>AI updates.</b> Daily summaries, weekly reports and to-do checks share a daily run limit and budget. Long inputs can exhaust the budget sooner. Earlier gifts and uninterrupted renewals on the same plan and cycle keep their limits. New limits apply when you resubscribe or change plans or billing cycles. Adding Credits does not raise these limits.",
      { app: "<b>Welcome gift.</b> After 10 minutes of total use, new users can click the gift button while signed in to claim 1,000 free Credits. Time before sign-in counts too. ",
        web: "<b>Free Gift.</b> After 10 minutes of use, new users can sign in and click the gift icon in the app to claim 1,000 free Credits. ",
        common: "One gift per account and device. Gift Credits expire 30 days after you claim them. AI summaries and to-do updates are included for the same 30 days and use no Credits. Previously granted lifetime Credits keep their original terms. No card or automatic billing." },
      "<b>Extra Credits.</b> One-time purchases. Pro and Max can add 2,000 Credits for $5, 8,000 for $20, 20,000 for $50 or 40,000 for $100. With automatic reload, which you can turn on and off in the app, the same packs cost 40% less. Gift or plan Credits are used first. Purchased Credits never expire while your account is open and remain usable for Ask AI and Chats with the entry model after your plan ends.",
      "Prices are in USD. Subscriptions renew automatically on your chosen cycle until canceled."
    ],
  };
  const zhs = {
    title: "电脑帮你<mark>记住</mark>，AI 帮你整理",
    sub: "本地搜索免费。先用新人礼包体验 AI，再选合适的套餐。",
    cycle: "计费周期",
    monthly: "月付",
    annual: "年付",
    off: "省 {0}%",
    offMost: "最多省 {0}%",
    recommend: "✦ 日常办公推荐",
    free: "免费版",
    taglines: ["记得几个字，就能找回那一页。", "日常随时问，周报自动写。", "复杂问题，交给更强的 AI。"],
    permanent: "永久免费",
    per: "/ 月",
    first: "首月",
    was: "原价",
    freeNote: "无需绑卡，录制和本地搜索不限次数",
    offer: "首月 {price}，之后每月自动续费 {regular}，可随时取消。优惠保留到 {date}",
    monthlyNote: "每月自动续费，可随时取消",
    annualNote: "每年 {0} 一次付清，自动续费，可随时取消",
    gift: "新人礼包",
    webGift: { title: "新人礼包", amount: "免费领取 1,000 点", term: "领取后 30 天有效", extra: "AI 整理每天最多 2 次", stamp: "无需绑卡" },
    trial: "新用户累计使用满 10 分钟，登录后可手动领取 <strong>1,000 点</strong>和 AI 整理体验。领取后 30 天有效，无需绑卡。",
    labels: ["看看免费版能做什么", "查看 Pro 权益", "查看 Max 权益"],
    size: "点数是 Pro 的",
    times: "{0} 倍",
    list: ["、", " 或 "],
    resets: {7: "每周", 14: "每两周", month: "每月"},
    only: ["（{0}）", "或"],
    compare: "查看完整套餐对比",
    limits: "这里显示新套餐和新礼包的整理上限，另有每日处理预算。",
    limitsApp: "你自己的额度见下方「你的套餐」。",
    feature: "功能",
    benefits: [
      [
        "<b>不限次数</b>录制和本地搜索",
        "<b>本地关键词搜索，毫秒级响应</b>",
        "<b>连接十几个常用 app</b>，体验 AI 在邮箱、Notion 和 GitHub 里帮你找答案",
        "<b>个人待办清单</b>，同步 iPhone 上的提醒事项和日历，体验 AI 自动检查进度",
        "剪贴板历史、一键截图、<span class='dp-transfer'><b>超快速文件传输</b>（iPhone）</span>",
        "记忆在本机<b>加密</b>保存，支持备份到自己的 Google Drive"
      ],
      [
        "包含免费版全部功能，解锁 <b>AI 对话与自动整理</b>",
        "<b>每周都有新点数</b>，问 AI 和对话共用",
        "<b>订阅就送 1 次免费重置</b>，3 个月内可把用掉的点数补回来",
        "<b>只记得个大概？</b> AI 快速查记录、找答案，还能点开相关截图和文件核对",
        "<b>AI 整理每天最多 6 次</b>，小结、周报和待办检查共享，不扣点数",
        "解锁更多 Claude 和 Gemini 模型，由 AI 根据问题<b>智能匹配</b>"
      ],
      [
        "包含 <b>Pro 全部功能</b>",
        "<b>Pro 的 {times} 倍点数</b>，{reset}重置，适合长对话、多轮追问和深度分析",
        "独享 <b>Claude Opus 5.6</b> 和<b style=\"white-space:nowrap\">最强分析能力</b>，一眼看清多份资料的关键差异",
        "<b>AI 整理每天最多 {updates} 次</b>，不扣点数",
        "<b>高峰期优先访问</b>",
        "<b>抢先体验</b>，新功能第一批用上，反馈优先处理"
      ]
    ],
    rows: [
      ["录制、本地搜索、时间线", "不限次数", "不限次数", "不限次数"],
      ["时间统计、待办、加密备份", "包含", "包含", "包含"],
      ["iPhone 超快速文件传输", "包含", "包含", "包含"],
      ["问 AI 和对话", "赠送 1,000 点，领取后 30 天有效", "每周都有新点数", "Pro 的 {times} 倍点数"],
      ["点数重置", "—", "每周", "{Resets}"],
      ["免费重置", "—", "订阅就送 1 次", "订阅就送 1 次"],
      ["AI 整理", "前 30 天每天最多 2 次", "每天最多 6 次", "每天最多 {updates} 次"],
      ["智能选择模型", "优先用 Haiku 5.5", "优先用 Claude Sonnet 5.6", "优先用 Claude Opus 5.6"],
      ["手动选择模型", "可选 Haiku 5.5、Flash-Lite、Sonnet 5.6", "免费版模型，另加 Gemini 3.8 Flash 和 Gemini 4 Carbon", "全部 Pro 模型，另加 Claude Opus 5.6"],
      ["高峰期优先访问", "—", "—", "Opus 只对 Max 开放，高峰期也不用跟其他用户抢"],
      ["每日小结 / 周报", "体验期使用 Haiku", "默认 Flash-Lite / 3.8 Flash，可更换", "默认均为 3.8 Flash，可换用 Opus"],
      ["月付", "$0", "{pro}/月{friendMonth}", "{month}/月"],
      ["年付", "$0", "折合 {proEach}/月（省 {proOff}%），每年 {proYear} 一次付清", "折合 {each}/月（省 {off}%），每年 {year} 一次付清"]
    ],
    friends: {
      list: ["<b>邀请朋友，双方各得一个月 90% off，仅 {invited}</b>，最多邀请 5 位，满 2 位再送 2,000 点", "<b>成功邀请 5 位朋友，得一个月 Max：{save} off</b>，满 2 位就送 2,000 点"],
      tickets: [
        { title: "邀请朋友", amount: "仅 {invited} <s>{pro}</s>", term: "双方各得一个月，60 天内最多 5 位", yearly: "只用于月付", stamp: "90% off" },
        { title: "成功邀请 5 位朋友", amount: "{save} 优惠券", term: "月付一次，任选一档，6 个月内有效", extra: "满 2 位就送 2,000 点，60 天内有效", stamp: "{save} off" }],
      card: { title: "邀请朋友，双方各得<span class='dp-keep'>一个月 {Pro}</span>：90% off，仅 {invited}", how: "朋友付款成功后，你下个月的 {Pro} 也仅 {invited}。",
        soon: "限时", days: ["60", "天"], most: "每人最多邀请 5 位", each: "90% off {Pro}", gets: {2: "赠送 2,000 点", 5: "{save} off {Max}"},
        place: "邀请码在 app 的「设置 → 邀请朋友」里。" },
      month: "。用朋友的邀请码，首月 {invited}",
      row: ["邀请朋友", "每成功一位，得一个月 90% off 的 Pro，仅 {invited}，最多 5 位。满 2 位再送 2,000 点", "每成功一位，得一个月 90% off，仅 {invited}，最多 5 位。满 2 位再送 2,000 点", "满 2 位送 2,000 点，满 5 位得一个月 Max：{save} off"],
      note: "<b>邀请朋友</b> 邀请码在桌面版的「设置」里。每个账号有 60 天可以邀请朋友，最多 5 位，从 app 第一次显示倒计时那天算起。朋友在这 60 天内填好你的邀请码就算，之后再付款也可以。新用户注册后 45 天内填写并开始 Pro 月付，第一个月 {invited}，之后每月自动续费 {pro}，可随时取消。朋友付款成功后，你也得到一个月 90% off 的 Pro，下次续费时自动使用，每个月用一个。还没订阅的，用在开始 Pro 的第一个月。每个奖励 6 个月内有效，用完后按原价续费。第 2 位朋友还会带来 2,000 点，自动到账，60 天内有效，没有订阅也能用。成功邀请 5 位后，再得一个月 Max 优惠，按选的那一档减 {save}，6 个月内有效。这些优惠只用于月付，不能和优惠码一起用。每个人、每台电脑、每张银行卡只能当一次新朋友。朋友的第一笔付款退款后，对应的奖励会取消。",
      gift: "有朋友的邀请码也可以领礼包。注册后 45 天内开始 Pro 月付，第一个月 {invited}。"
    },
    notes: [
      "<b>搜索速度</b> 项目在 113 MB 本地数据库上的一次关键词检索测试结果为 73 毫秒。实际速度取决于设备、数据量和关键词，不含打开文件、加载网页或 AI 回答的时间。",
      "<b>点数怎么算？</b> 问 AI 和对话共用点数。用的模型不同、阅读的资料长短不同，每次花的点数也不同。桌面版的自动模式下，一次不联网的提问，礼包大约 2 到 3 点，Pro 大约 10 到 35 点，Max 大约 15 到 80 点，对话越长越多。Claude 5.6 模型需要桌面版 1.0.7 或更高版本。iPhone 版和更早的版本在自动模式下用 Haiku、Gemini 3.8 Flash 或 Gemini 4 Carbon。Pro 的点数每周重置，Max 的点数{resets}重置。月付和年付都从订阅日期和时间（UTC）算起。每个月的最后一周（或两周）可能长几天，到下个月的订阅日才重置。没用完的不累计。具体点数见使用条款。原来每月重置的会员，按原套餐和付费周期续费时不变。",
      "<b>联网</b> 桌面版 1.0.7 起，AI 需要时会自动上网。有可用来源的搜索每次 20 点，两次共 40 点。打开一个网页 5 点。AI 回答的用量另计。没有可用来源时只按实际用量扣点。1.0.2 至 1.0.6 版按不同搜索词计费，每个 20 点，已含 AI 用量。更早版本按应用内显示的价格计费。",
      "<b>点数不足</b> 桌面版 1.0.2 起，余额不足时会暂停当前步骤。等点数重置或一次性加购，确认余额足够后点击「继续」。",
      "<b>免费重置</b> 新订阅 Pro 或 Max，或升级到更高的套餐，每个账号送 1 次。3 个月内可以在桌面版的「设置 → 订阅」里使用，把上次重置后用掉的套餐点数补回来，最多补回半个月的量。下次重置日期不变。续费和加购点数不赠送。",
      "<b>AI 整理</b> 每日小结、周报和待办检查共用每日次数与预算。内容越多，越可能先用完预算。此前已领取的礼包和同周期的原套餐续费保留原额度。重新订阅、换套餐或更改付费周期后适用新额度。加购点数不增加整理额度。",
      { app: "<b>新人如何领取？</b> 新用户累计使用 DeskMemory 满 10 分钟后，可在登录状态下点击礼包按钮，免费领取 1,000 点，领取后 30 天有效。登录前的使用时间也计入进度。",
        web: "<b>新人礼包</b> 新用户累计使用满 10 分钟，登录后可在应用内点击礼物图标领取 1,000 点，领取后 30 天有效。",
        common: "每个账号、每台设备限领一次。另享 30 天 AI 整理体验，不消耗点数。到期后未用完的赠送点数失效。此前已领取的永久礼包不受影响。无需绑卡，不自动扣费。" },
      "<b>点数不够用？</b> Pro 和 Max 可一次性加购 2,000 点（$5）、8,000 点（$20）、20,000 点（$50）或 40,000 点（$100）。在应用里开启自动加购后，同样的点数包享六折，可随时关闭。优先使用赠送或套餐点数。账号存续期间加购点数不会过期，套餐到期后仍可通过基础模型问 AI 和对话。",
      "价格均为美元。付费订阅按所选周期自动续费，可随时取消续费。"
    ],
  };
  const zht = {
    title: "電腦幫你<mark>記住</mark>，AI 幫你整理",
    sub: "本機搜尋免費。先用新人禮包體驗 AI，再選合適的方案。",
    cycle: "計費週期",
    monthly: "月付",
    annual: "年付",
    off: "省 {0}%",
    offMost: "最多省 {0}%",
    recommend: "✦ 日常辦公推薦",
    free: "免費版",
    taglines: ["記得幾個字，就能找回那一頁。", "日常隨時問，週報自動寫。", "複雜問題，交給更強的 AI。"],
    permanent: "永久免費",
    per: "/ 月",
    first: "首月",
    was: "原價",
    freeNote: "無需綁卡，錄製和本機搜尋不限次數",
    offer: "首月 {price}，之後每月自動續訂 {regular}，可隨時取消。優惠保留到 {date}",
    monthlyNote: "每月自動續訂，可隨時取消",
    annualNote: "每年 {0} 一次付清，自動續訂，可隨時取消",
    gift: "新人禮包",
    webGift: { title: "新人禮包", amount: "免費領取 1,000 點", term: "領取後 30 天有效", extra: "AI 整理每天最多 2 次", stamp: "無需綁卡" },
    trial: "新用戶累計使用滿 10 分鐘，登入後可手動領取 <strong>1,000 點</strong>和 AI 整理體驗。領取後 30 天有效，無需綁卡。",
    labels: ["看看免費版能做什麼", "檢視 Pro 權益", "檢視 Max 權益"],
    size: "點數是 Pro 的",
    times: "{0} 倍",
    list: ["、", " 或 "],
    resets: {7: "每週", 14: "每兩週", month: "每月"},
    only: ["（{0}）", "或"],
    compare: "檢視完整方案比較",
    limits: "此處列出新方案與新禮包的整理上限，另有每日處理預算。",
    limitsApp: "你自己的額度見下方「你的方案」。",
    feature: "功能",
    benefits: [
      [
        "<b>不限次數</b>錄製和本機搜尋",
        "<b>本機關鍵字搜尋，毫秒級回應</b>",
        "<b>連接十幾個常用 App</b>，體驗 AI 在信箱、Notion 和 GitHub 裡幫你找答案",
        "<b>個人待辦清單</b>，同步 iPhone 上的提醒事項和行事曆，體驗 AI 自動檢查進度",
        "剪貼簿記錄、一鍵截圖、<span class='dp-transfer'><b>超快速檔案傳輸</b>（iPhone）</span>",
        "記憶在本機<b>加密</b>儲存，支援備份到自己的 Google Drive"
      ],
      [
        "包含免費版全部功能，解鎖 <b>AI 對話與自動整理</b>",
        "<b>每週都有新點數</b>，問 AI 和對話共用",
        "<b>訂閱就送 1 次免費重設</b>，3 個月內可把用掉的點數補回來",
        "<b>只記得個大概？</b> AI 快速查記錄、找答案，還能點開相關截圖和檔案核對",
        "<b>AI 整理每天最多 6 次</b>，摘要、週報和待辦檢查共用，不扣點數",
        "解鎖更多 Claude 和 Gemini 模型，由 AI 根據問題<b>智慧匹配</b>"
      ],
      [
        "包含 <b>Pro 全部功能</b>",
        "<b>Pro 的 {times} 倍點數</b>，{reset}重設，適合長對話、多輪追問和深度分析",
        "獨享 <b>Claude Opus 5.6</b> 和<b style=\"white-space:nowrap\">最強分析能力</b>，一眼看清多份資料的關鍵差異",
        "<b>AI 整理每天最多 {updates} 次</b>，不扣點數",
        "<b>尖峰時段優先使用</b>",
        "<b>搶先體驗</b>，新功能第一批用上，回饋優先處理"
      ]
    ],
    rows: [
      ["錄製、本機搜尋、時間軸", "不限次數", "不限次數", "不限次數"],
      ["時間統計、待辦、加密備份", "包含", "包含", "包含"],
      ["iPhone 超快速檔案傳輸", "包含", "包含", "包含"],
      ["問 AI 和對話", "贈送 1,000 點，領取後 30 天有效", "每週都有新點數", "Pro 的 {times} 倍點數"],
      ["點數重設", "—", "每週", "{Resets}"],
      ["免費重設", "—", "訂閱就送 1 次", "訂閱就送 1 次"],
      ["AI 整理", "前 30 天每天最多 2 次", "每天最多 6 次", "每天最多 {updates} 次"],
      ["智慧選擇模型", "優先用 Haiku 5.5", "優先用 Claude Sonnet 5.6", "優先用 Claude Opus 5.6"],
      ["手動選擇模型", "可選 Haiku 5.5、Flash-Lite、Sonnet 5.6", "免費版模型，另加 Gemini 3.8 Flash 和 Gemini 4 Carbon", "全部 Pro 模型，另加 Claude Opus 5.6"],
      ["尖峰時段優先使用", "—", "—", "Opus 只對 Max 開放，尖峰時段也不用跟其他使用者搶"],
      ["每日摘要 / 週報", "體驗期使用 Haiku", "預設 Flash-Lite / 3.8 Flash，可更換", "預設均為 3.8 Flash，可換用 Opus"],
      ["月付", "$0", "{pro}/月{friendMonth}", "{month}/月"],
      ["年付", "$0", "折合 {proEach}/月（省 {proOff}%），每年 {proYear} 一次付清", "折合 {each}/月（省 {off}%），每年 {year} 一次付清"]
    ],
    friends: {
      list: ["<b>邀請朋友，雙方各得一個月 90% off，僅 {invited}</b>，最多邀請 5 位，滿 2 位再送 2,000 點", "<b>成功邀請 5 位朋友，得一個月 Max：{save} off</b>，滿 2 位就送 2,000 點"],
      tickets: [
        { title: "邀請朋友", amount: "僅 {invited} <s>{pro}</s>", term: "雙方各得一個月，60 天內最多 5 位", yearly: "只用於月付", stamp: "90% off" },
        { title: "成功邀請 5 位朋友", amount: "{save} 優惠券", term: "月付一次，任選一種規格，6 個月內有效", extra: "滿 2 位就送 2,000 點，60 天內有效", stamp: "{save} off" }],
      card: { title: "邀請朋友，雙方各得<span class='dp-keep'>一個月 {Pro}</span>：90% off，僅 {invited}", how: "朋友付款成功後，你下個月的 {Pro} 也僅 {invited}。",
        soon: "限時", days: ["60", "天"], most: "每人最多邀請 5 位", each: "90% off {Pro}", gets: {2: "贈送 2,000 點", 5: "{save} off {Max}"},
        place: "邀請碼在 app 的「設定 → 邀請朋友」裡。" },
      month: "。用朋友的邀請碼，首月 {invited}",
      row: ["邀請朋友", "每成功一位，得一個月 90% off 的 Pro，僅 {invited}，最多 5 位。滿 2 位再送 2,000 點", "每成功一位，得一個月 90% off，僅 {invited}，最多 5 位。滿 2 位再送 2,000 點", "滿 2 位送 2,000 點，滿 5 位得一個月 Max：{save} off"],
      note: "<b>邀請朋友</b> 邀請碼在桌面版的「設定」裡。每個帳號有 60 天可以邀請朋友，最多 5 位，從 app 第一次顯示倒數計時那天算起。朋友在這 60 天內填好你的邀請碼就算，之後再付款也可以。新用戶註冊後 45 天內填寫並開始 Pro 月付，第一個月 {invited}，之後每月自動續訂 {pro}，可隨時取消。朋友付款成功後，你也得到一個月 90% off 的 Pro，下次續訂時自動使用，每個月用一個。還沒訂閱的，用在開始 Pro 的第一個月。每個獎勵 6 個月內有效，用完後按原價續訂。第 2 位朋友還會帶來 2,000 點，自動入帳，60 天內有效，沒有訂閱也能用。成功邀請 5 位後，再得一個月 Max 優惠，依選擇的規格減 {save}，6 個月內有效。這些優惠只用於月付，不能和優惠碼一起用。每個人、每台電腦、每張銀行卡只能當一次新朋友。朋友的第一筆付款退款後，對應的獎勵會取消。",
      gift: "有朋友的邀請碼也可以領禮包。註冊後 45 天內開始 Pro 月付，第一個月 {invited}。"
    },
    notes: [
      "<b>搜尋速度</b> 專案在 113 MB 本機資料庫上的一次關鍵字檢索測試結果為 73 毫秒。實際速度取決於裝置、資料量和關鍵字，不含開啟檔案、載入網頁或 AI 回答的時間。",
      "<b>點數怎麼算？</b> 問 AI 和對話共用點數。用的模型不同、閱讀的資料長短不同，每次花的點數也不同。桌面版的自動模式下，一次不連網的提問，禮包大約 2 到 3 點，Pro 大約 10 到 35 點，Max 大約 15 到 80 點，對話越長越多。Claude 5.6 模型需要桌面版 1.0.7 或更新版本。iPhone 版和更早的版本在自動模式下用 Haiku、Gemini 3.8 Flash 或 Gemini 4 Carbon。Pro 的點數每週重設，Max 的點數{resets}重設。月付和年付都從訂閱日期和時間（UTC）算起。每個月的最後一週（或兩週）可能長幾天，到下個月的訂閱日才重設。沒用完的不累計。具體點數見使用條款。原本每月重設的會員，依原方案和付款週期續訂時不變。",
      "<b>連網</b> 桌面版 1.0.7 起，AI 需要時會自動上網。有可用來源的搜尋每次 20 點，兩次共 40 點。打開一個網頁 5 點。AI 回答的用量另計。沒有可用來源時只依實際用量扣點。1.0.2 至 1.0.6 版依不同搜尋詞計費，每個 20 點，已含 AI 用量。更早版本依應用程式內顯示的價格計費。",
      "<b>點數不足</b> 桌面版 1.0.2 起，餘額不足時會暫停目前的步驟。等點數重設或一次加購，確認餘額足夠後點選「繼續」。",
      "<b>免費重設</b> 新訂閱 Pro 或 Max，或升級到更高的方案，每個帳號送 1 次。3 個月內可以在桌面版的「設定 → 訂閱」裡使用，把上次重設後用掉的方案點數補回來，最多補回半個月的量。下次重設日期不變。續訂和加購點數不贈送。",
      "<b>AI 整理</b> 每日摘要、週報和待辦檢查共用每日次數與預算。內容越多，越可能先用完預算。先前已領取的禮包和同週期的原方案續訂保留原額度。重新訂閱、變更方案或付款週期後適用新額度。加購點數不會增加整理額度。",
      { app: "<b>新人如何領取？</b> 新用戶累計使用 DeskMemory 滿 10 分鐘後，可在登入狀態下點選禮包按鈕，免費領取 1,000 點，領取後 30 天有效。登入前的使用時間也計入進度。",
        web: "<b>新人禮包</b> 新用戶累計使用滿 10 分鐘，登入後可在應用程式內點選禮物圖示領取 1,000 點，領取後 30 天有效。",
        common: "每個帳號、每台裝置限領一次。另享 30 天 AI 整理體驗，不消耗點數。到期後未用完的贈送點數失效。先前已領取的永久禮包不受影響。無需綁卡，不自動扣費。" },
      "<b>點數不夠用？</b> Pro 和 Max 可一次性加購 2,000 點（$5）、8,000 點（$20）、20,000 點（$50）或 40,000 點（$100）。在應用程式裡開啟自動加購後，同樣的點數包享六折，可隨時關閉。優先使用贈送或方案點數。帳號存續期間加購點數不會過期，方案到期後仍可透過基礎模型問 AI 和對話。",
      "價格均為美元。付費訂閱按所選週期自動續訂，可隨時取消。"
    ],
  };
  const crown = '<svg class="dp-crown" viewBox="0 0 15 10" shape-rendering="crispEdges"><path fill="#281830" d="M0 2h2v1h2v1h1V2h1V0h3v2h1v2h1V3h2V2h2v5h-1v3H1V7H0z"/><path fill="#ffcb31" d="M1 4h2v1h3V3h1V1h1v2h1v2h3V4h2v2h-1v3H2V6H1z"/><path fill="#fd6383" d="M7 5h1v2H7z"/></svg>';

  const tiers = ["free", "pro", "max"];
  function mascot(tier, brain) {
    const head = brain || '<img src="/img/brain.png?v=50bbb2c75537" alt="">';
    const shades = brain
      ? '<svg viewBox="0 0 16 16" shape-rendering="crispEdges"><path fill="#1e1530" d="M0 8h16v1h-2v2h-4V9H6v2H2V9H0z"/><path fill="#9087be" d="M3 9h1v1H3zM11 9h1v1h-1z"/></svg>'
      : '<img src="/img/sunglasses.png?v=c679e1163507" alt="">';
    const accessory = tier === "max" ? shades + crown : tier === "pro" ? "<i>✦</i><i>✦</i>" : "";
    return `<div class="dp-mascot" aria-hidden="true">${head}${accessory}</div>`;
  }

  const giftBox = '<svg viewBox="0 0 16 16" shape-rendering="crispEdges" aria-hidden="true"><path fill="#261c37" d="M2 5h12v4h-1v6H3V9H2z"/><path fill="#ff96b8" d="M3 6h10v2H3zM4 9h8v5H4z"/><path fill="#ffd34d" d="M7 6h2v8H7z"/><path fill="#261c37" d="M4 1h3v1h1v3H5V4H4zM9 1h3v3h-1v1H8V2h1z"/><path fill="#ffd34d" d="M5 2h1v1h1v1H5zM10 2h1v2H9V3h1z"/><path fill="#fff" d="M4 9h2v1H4z" opacity=".6"/></svg>';
  function inviteFan(limit, label) {
    return `<i class="ivSheet" aria-hidden="true"></i><i class="ivSheet" aria-hidden="true"></i>
      <i class="ivCount" role="img" aria-label="${label}" title="${label}">×${limit}</i>`;
  }
  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (all, key) => values[key] ?? all);
  // The welcome gift on Free, and what invitations bring on Pro and Max
  function ticket(copy, i, values, year) {
    const {title, amount, term, extra, yearly, stamp} = i ? copy.friends.tickets[i - 1] : copy.webGift;
    const caption = [term, (year && yearly) || extra].filter(Boolean).join("<br>");
    return `<div class="dp-ticket" role="note" aria-label="${title}"${i ? ` data-soon="${copy.friends.card.soon}"` : ""}>
      ${i === 1 ? inviteFan(inviteSteps.length, copy.friends.card.most) : ""}
      <div class="dp-tstub">${[giftBox, "", crown][i]}<i></i><i></i></div>
      <div class="dp-tbody"><span class="dp-tkick">${title}</span><strong>${fill(amount, values)}</strong>
        <span>${fill(caption, values).replace(/ (?=[\d·\u4e00-\u9fff])/g, "\u00a0")}</span></div><em class="dp-tstamp">${fill(stamp, values)}</em>
    </div>`;
  }

  // The website shows what invitations bring once more, the way the app does: what for each friend, and for how long
  function invitation(copy, values) {
    const {title, how, soon, days, most, each, gets, place} = copy.friends.card;
    const say = text => fill(text.replace(/ (?=\{invited\})/g, "\u00a0"), {...values, Pro: '<i class="dp-plan">Pro</i>', Max: '<i class="dp-plan gold">Max</i>'});
    return `<section class="dp-invite" aria-labelledby="dpInvite">
      <div class="dp-ivtop"><div><h3 id="dpInvite">${say(title)}</h3><p>${say(how)}</p></div>
        <div class="dp-ivtime"><em class="dp-tstamp">${soon}</em><span><b>${days[0]}</b> ${days[1]}</span><small>${most}</small></div></div>
      <ol>${inviteSteps.map(n => `<li>${gets[n] ? `<span class="dp-ivget${n === inviteSteps.length ? " gold" : ""}">${say(gets[n])}</span>` : ""}
        <img src="/img/brain.png?v=50bbb2c75537" alt=""><b>${n}</b><small>${say(each)}</small></li>`).join("")}</ol>
      <p class="dp-ivplace">${place}</p>
    </section>`;
  }

  function html(lang, year, app = null, size = sizes[0].id) {
    const copy = lang === "en" ? en : ["zht", "zh-Hant"].includes(lang) ? zht : zhs;
    // Invitations: always on the website, in the app while its server offers them
    const friends = !app || app.invites ? copy.friends : null;
    const names = [copy.free, "Pro", "Max"];
    const offered = (app?.sizes || sizes).map(s => ({...s, off: saving(s), save: half(s)}));
    const max = offered.find(s => s.id === size) || offered[0], one = app?.pro || pro;
    // The table has one column for Max, so it lists every size: "5, 10 or 25".
    const every = key => {
      const values = [...new Set(offered.map(s => s[key]))], last = values.pop();
      return values.length ? values.join(copy.list[0]) + copy.list[1] + last : last;
    };
    const all = Object.fromEntries(["times", "updates", "month", "year", "each", "off", "save"].map(key => [key, every(key)]));
    // "every two weeks (5×, 10×) or every month (25×)". Only "every two weeks" when all sizes do that.
    const reset = size => copy.resets[size.days || "month"], kinds = [...new Set(offered.map(reset))];
    all.resets = kinds.map(kind => kinds.length < 2 ? kind : kind + copy.only[0].replace("{0}", offered.filter(s => reset(s) === kind)
      .map(s => copy.times.replace("{0}", s.times)).join(copy.list[0]))).join(copy.only[1]);
    all.Resets = all.resets[0].toUpperCase() + all.resets.slice(1);
    const proOff = saving(one), most = Math.max(proOff, ...offered.map(s => s.off));
    Object.assign(all, {pro: one.month, proYear: one.year, proEach: one.each, proOff, invited});
    all.friendMonth = friends ? fill(friends.month, all) : "";
    const monthly = ["$0", one.month, max.month];
    // What this account can get a first month for, in the app: {price, date}
    const deals = tiers.map(tier => !year && app?.deals?.[tier]);
    const prices = year ? ["$0", one.each, max.each] : monthly.map((price, i) => deals[i] ? deals[i].price : price);
    const notes = [copy.freeNote, copy.monthlyNote, copy.monthlyNote].map((note, i) => deals[i]
      ? fill(copy.offer, {...deals[i], regular: monthly[i]}) : note);
    // 12-25: a yearly plan shows what it is a month and how much that saves, and in the note what is paid at once
    if (year) [notes[1], notes[2]] = [one, max].map(plan => copy.annualNote.replace("{0}", plan.year));
    const off = (words, percent) => percent > 0 ? `<small class="dp-off">${words.replace("{0}", percent)}</small>` : "";
    const picker = offered.length < 2 ? "" : `<div class="dp-size" role="group" aria-label="${copy.size}">
      <span aria-hidden="true">${copy.size}</span><div>${offered.map(s => `<button type="button" data-size="${s.id}"
        aria-pressed="${s === max}">${copy.times.replace("{0}", s.times)}</button>`).join("")}</div></div>`;
    const cards = tiers.map((tier, i) => {
      const current = app?.current === tier && (!app.currentCycle || app.currentCycle === (year ? "year" : "month")) &&
        (tier !== "max" || !app.currentSize || app.currentSize === max.id);
      const label = current ? `<span class="dp-current">${app.currentLabel}</span>` : "";
      const ribbon = tier === "pro" && !["pro","max"].includes(app?.current)
        ? `<span class="dp-ribbon">${copy.recommend}</span>` : "";
      const compare = `<button type="button" class="dp-action" data-compare="${tier}">${copy.labels[i]}</button>`;
      const unit = !i ? copy.permanent : deals[i] ? copy.first : copy.per;
      const extra = !app || tier === "max" && !!picker;                       // more than the list in that row
      const original = deals[i] ? `<s class="dp-was" aria-label="${copy.was} ${monthly[i]}">${monthly[i]}</s>` : "";
      // The website has a ticket for it instead
      const list = app && i && friends ? [...copy.benefits[i], friends.list[i - 1]] : copy.benefits[i];
      return `<article class="plan ${tier}${current ? " cur" : ""}">
        ${ribbon}<div class="dp-top"><h3 class="dp-name">${names[i]}</h3>${label}${mascot(tier, app?.brain)}</div>
        <p class="dp-tagline">${copy.taglines[i]}</p>
        <div class="pprice"><strong>${prices[i]}</strong>${original}${unit}${year && i ? `<s class="dp-monthly" aria-label="${copy.monthly} ${monthly[i]}">${monthly[i]}</s>` + off(copy.off, tier === "max" ? max.off : proOff) : ""}</div>
        ${app ? "" : `<p class="dp-note">${notes[i]}</p>`}
        ${extra ? '<div class="dp-listwrap">' : ""}${tier === "max" ? picker : ""}
        <ul class="dp-list">${list.map(text => `<li>${fill(text, {...max, reset: reset(max), invited})}</li>`).join("")}</ul>
        ${app ? "" : ticket(copy, i, {...all, save: max.save}, year)}${extra ? "</div>" : ""}
        <div class="dp-footer">${current && app?.actions[tier] ? compare + `<div class="dp-extra">${app.actions[tier]}</div>` : app?.actions[tier] || compare}${app ? `<p class="dp-note dp-under">${notes[i]}</p>` : ""}</div>
      </article>`;
    });
    const table = friends ? [...copy.rows.slice(0, -2), friends.row, ...copy.rows.slice(-2)] : copy.rows;       // above the prices
    const rows = table.map(row => `<tr>${row.map(cell => `<td>${fill(cell, all)}</td>`).join("")}</tr>`).join("");
    const details = copy.notes.flatMap(note => typeof note === "string" ? [note]
      : [(app ? note.app : note.web) + note.common + (friends ? friends.gift : ""), ...(friends ? [friends.note] : [])]);
    return `<div class="dmPlans">
      ${app ? "" : `<h2 class="dp-title">${copy.title}</h2><p class="dp-sub">${copy.sub}</p>`}
      <div class="dp-cycle" role="group" aria-label="${copy.cycle}">
        ${["month","year"].map((cycle, i) => `<button type="button" data-cycle="${cycle}"
          aria-pressed="${year === Boolean(i)}" ${app?.waiting ? "disabled" : ""}>
          ${i ? copy.annual + off(offered.every(s => s.off === proOff) ? copy.off : copy.offMost, most) : copy.monthly}</button>`).join("")}
      </div>
      <div class="plans prices">${cards.join("")}</div>
      ${app?.showGift ? `<div class="dp-gift"><b>${copy.gift}</b><span>${copy.trial}${friends ? fill(friends.gift, all) : ""}</span></div>` : ""}
      <p class="dp-limits">${copy.limits}${app ? copy.limitsApp : ""}</p>
      <details><summary>${copy.compare}</summary>
        <div class="dp-scroll" tabindex="0" role="region" aria-label="${copy.compare}">
          <table><thead><tr>${[copy.feature, ...names].map(name => `<th scope="col">${name}</th>`).join("")}</tr></thead>
          <tbody>${rows}</tbody></table>
        </div>
        ${details.map(note => `<p>${fill(note, all)}</p>`).join("")}
      </details>
      ${app ? "" : invitation(copy, {...all, save: max.save})}
    </div>`;
  }

  // change({year}) or change({size}) draws the cards again and returns the new ones.
  function wire(root, change) {
    const details = root.querySelector("details");
    root.querySelectorAll("[data-cycle],[data-size]").forEach(btn => btn.onclick = () => {
      if (btn.getAttribute("aria-pressed") === "true") return;
      const {cycle, size} = btn.dataset;
      const open = details.open, tier = details.dataset.tier;
      const next = change(cycle ? {year: cycle === "year"} : {size: +size});
      if (!next) return;
      next.querySelector(cycle ? `[data-cycle="${cycle}"]` : `[data-size="${size}"]`).focus({preventScroll:true});
      if (open) {
        next.querySelector("details").open = true;
        if (tier) next.querySelector("details").dataset.tier = tier;
      }
    });
    root.querySelectorAll("[data-compare]").forEach(btn => btn.onclick = () => {
      const tier = btn.dataset.compare;
      details.dataset.tier = tier;
      details.open = true;
      const column = details.querySelectorAll("th")[tiers.indexOf(tier) + 1];
      const scroll = details.querySelector(".dp-scroll");
      scroll.scrollLeft = column.offsetLeft - details.querySelector("th").offsetWidth;
      details.querySelector("summary").focus({preventScroll:true});
      details.scrollIntoView({block:"start"});
    });
    details.ontoggle = () => { if (!details.open) delete details.dataset.tier; };
  }
  return {html, wire, sizes, pro, inviteFan};
})();
