"""Everyday Chinese screens as web pages: what people have open all day, in the sizes of the real programs.

All text is made up. No sentence, name or company comes from a real screen, and none of the sentences was used
while deskmemory/textlines.py was written.
"""
from __future__ import annotations

import base64
import io
import random
from html import escape

from PIL import Image, ImageDraw

SENTENCES = """新买的窗帘尺寸不对，商家答应免费换货，但是来回的快递得自己先垫付。
周五之前要把季度总结写完，数据部分可以直接引用上个月的分析报告。
小区停水通知贴在电梯里，时间是明早九点到下午四点，记得提前接几桶水。
这趟高铁经过六个站，全程不到三小时，靠窗的座位已经卖光了。
护照照片必须是白色背景，不能戴眼镜，耳朵和眉毛都要露出来。
服务器昨晚重启过两次，日志显示内存占用过高，需要排查是哪个进程引起的。
奶奶做的酸菜饺子特别香，每次回去都要带两大盒冻在冷柜里慢慢吃。
保险公司要求提供维修发票原件，照片不行，邮寄大概需要一个星期。
羽毛球馆晚上六点以后按小时收费，会员可以提前三天在小程序上订场。
客户对第二版设计比较满意，只希望标题再大一点，按钮换成深绿色。
孩子发烧到三十八度五，医院排队要两个小时，先吃退烧药观察一晚。
搬家公司报价八百，包含拆装家具，钢琴和鱼缸需要另外加钱。
这篇论文引用了大量近五年的实验结果，不过样本数量偏少，说服力有限。
阳光好的时候把被子拿出去晒，傍晚之前一定收回来，不然会返潮。
系统升级以后找不到导出功能，原来是被移动到右上角的更多菜单里了。
房产证办理进度可以在网上查询，输入身份证后四位和受理编号即可。
新同事下周一入职，工位和电脑已经准备好，门禁卡找行政领取。
今年的年会改成户外烧烤，预算比去年少一半，节目由各组自己准备。
自行车链条掉了，路边修车师傅五分钟就弄好，只收了十块钱。
这部纪录片讲的是高原牧民的四季生活，画面安静，配乐也很克制。
超市会员日鸡蛋打八折，牛奶第二件半价，收银台前面排了很长的队。
电影散场已经十一点半，末班公交早就开走，只能和朋友拼车回去。
面包放在常温下最多保存三天，吃不完的切片冷冻，想吃时直接烤。
老师建议每天朗读二十分钟，先模仿语调，再慢慢纠正单词的重音。
空运比海运贵四倍，但是客户催得急，只好先发一小部分样品过去。
审计人员下午来取凭证，请把去年第三季度的银行对账单单独装订。
登山鞋要比平时大半码，下坡的时候脚趾才不会顶到前面磨出水泡。
代码合并之前至少需要两个人检查，自动测试全部通过才能发布。
隔壁装修从早上八点敲到中午，物业沟通以后答应周末不再施工。
这家民宿离海边步行三分钟，老板每天早上会送一份手工豆花。
转账之前务必核对收款人姓名，陌生号码发来的链接一律不要点。
种在窗台上的薄荷长得很快，剪下来泡水喝，过几天又冒出新芽。
春节期间快递停运六天，需要的年货最好在腊月二十以前下单。
合租的室友下个月回老家发展，空出来的那间朝南，带独立卫生间。
体检报告显示维生素偏低，建议多晒太阳，三个月后再抽血确认。
订单超过两百元免运费，偏远地区除外，具体名单见页面底部说明。""".splitlines()
MENU = ("文件 开始 插入 布局 公式 数据 审阅 视图 帮助 粘贴 剪切 复制 格式刷 加粗 对齐 自动换行 合并居中 条件格式 排序 筛选 "
        "查找 替换 共享 批注 收藏 历史 下载 扩展 登录 注册 购物车 优惠券 客服 退货 评价 详情 推荐 热门 关注 粉丝").split()
PEOPLE = "方雨桐 高明远 丁可欣 潘志强 罗小曼 邓凯文 石佳宁 秦思远 贺晓燕 金浩宇".split()
FIRMS = "东篱食品 南屿家居 西岭机电 北辰纸业 明川纺织 同禾农业 启航文教 银杏医疗".split()
GOODS = "羊毛围巾 实木书架 儿童水杯 无线键盘 露营帐篷 陶瓷花瓶 电热水壶 防滑拖鞋 折叠雨伞 台式风扇".split()
CITIES = "大连 南京 苏州 广州 重庆 西安 温哥华 芝加哥 迈阿密 波士顿".split()
STATES = {"已签收": "#2e7d32", "运输中": "#1565c0", "待付款": "#ef6c00", "已退款": "#c62828"}
SANS = "'Segoe UI','Microsoft YaHei UI','Microsoft YaHei',sans-serif"
SONG = "'SimSun','NSimSun',serif"
GREY = "color:#8a8f99;font-size:12px"


class Writer(random.Random):
    """Picks what stands where. The same seed gives the same page."""
    def sentences(self, n: int) -> str:
        return escape("".join(self.sample(SENTENCES, n)))

    def title(self, low: int, high: int) -> str:
        """The first clauses of a sentence, like a headline or a preview."""
        text, *more = self.choice(SENTENCES).rstrip("。").split("，")
        while more and len(text) < low:
            text += "，" + more.pop(0)
        return escape(text[:high])

    def day(self) -> str:
        return f"2026-{self.randint(1, 12):02d}-{self.randint(1, 28):02d}"


def box(css: str, *inside) -> str:
    return f'<div style="{css}">{"".join(map(str, inside))}</div>'


def words(css: str, texts) -> str:
    return "".join(f'<span style="{css}">{t}</span>' for t in texts)


def page(*body, font=SANS, size=14, ground="#fff", ink="#222") -> str:
    return (f"<!doctype html><meta charset=utf-8><style>*{{box-sizing:border-box}}body{{margin:0;height:100vh;overflow:hidden;"
            f"font:{size}px/1.6 {font};background:{ground};color:{ink}}}td{{border:1px solid #d9d9d9;padding:0 6px;white-space:nowrap;overflow:hidden}}"
            f"p{{margin:0 0 8px}}.row{{display:flex}}</style>{''.join(body)}")


def tabs(r: Writer, dark=False) -> str:
    bar, front, ink = ("#202124", "#35363a", "#e8eaed") if dark else ("#dee1e6", "#ffffff", "#3c4043")
    return box(f"display:flex;background:{bar};padding:6px 8px 0;font-size:12px;color:{ink}",
               *(box(f"width:210px;padding:6px 12px;border-radius:8px 8px 0 0;background:{bar if i else front}", r.title(6, 13)) for i in range(6)))


# ---- web sites ----------------------------------------------------------------------------------
def news(r):
    hot = (box("padding:7px 0;border-bottom:1px dashed #eee", f"<b style='color:#d33'>{i + 1}</b> ", r.title(8, 17)) for i in range(14))
    return page(tabs(r), box("background:#b8232f;color:#fff;padding:9px 60px;font-size:15px", words("margin-right:26px", "首页 时政 财经 科技 体育 娱乐 教育 健康 旅游 汽车".split())),
                box("display:flex;gap:40px;padding:18px 60px",
                    box("width:1000px", f"<h1 style='font-size:26px;margin:4px 0'>{r.title(14, 25)}</h1>", box(GREY, r.day(), " 09:42 来源：晨间周报 阅读 ", r.randint(900, 90000)),
                        *(f"<p style='text-indent:2em;font-size:16px;margin:14px 0'>{r.sentences(3)}</p>" for _ in range(8))), box("width:330px", *hot)))


def search(r):
    results = (box("margin-bottom:22px", box(GREY, "www.example.cn › 生活 › 经验"), box("font-size:18px;color:#1a0dab", r.title(10, 24)), box("color:#4d5156", r.sentences(2))) for _ in range(9))
    return page(tabs(r), box("padding:18px 160px", box("border:1px solid #ddd;border-radius:22px;padding:9px 20px;width:640px;font-size:16px", r.title(5, 12)),
                             box("margin:12px 0;font-size:13px;color:#5f6368", words("margin-right:22px", "全部 图片 资讯 视频 地图 购物 更多 工具".split())), box("width:640px", *results)))


def shop(r):
    goods = (box("width:222px;padding:10px;border:1px solid #f0f0f0", box(f"height:140px;background:hsl({r.randint(0, 360)} 30% 85%)"),
                 box("height:42px;line-height:20px;overflow:hidden;margin-top:8px", r.choice(GOODS), r.choice(["加厚保暖", "简约北欧风", "办公室专用", "新款升级"]), "包邮七天无理由退换"),
                 box("color:#e4393c;font-size:18px", "¥", r.randint(9, 900), ".00"), box(GREY, r.randint(100, 9000), " 条评价 ", r.choice(FIRMS), "旗舰店")) for _ in range(21))
    return page(tabs(r), box("background:#f5f5f5;padding:6px 80px;font-size:12px;color:#777", words("margin-right:18px", MENU[28:])), box("display:flex;flex-wrap:wrap;gap:8px;padding:16px 80px", *goods))


def comments(r):
    said = (box("display:flex;gap:14px;margin-bottom:18px", box(f"width:40px;height:40px;border-radius:50%;background:hsl({r.randint(0, 360)} 40% 45%)"),
                box("", box("font-size:13px;color:#9499a0", r.choice(PEOPLE)), box("font-size:15px", r.sentences(1)), box("font-size:13px;color:#9499a0", r.day(), " 点赞 ", r.randint(1, 900), " 回复"))) for _ in range(10))
    return page(tabs(r, dark=True), box("padding:18px 90px", box("font-size:20px;color:#fff", r.title(9, 22)), box("color:#9499a0;margin-bottom:20px", "全部评论 ", r.randint(90, 900), " 按热度 按时间"), *said),
                ground="#17181a", ink="#e3e5e7")


# ---- programs -----------------------------------------------------------------------------------
def sheet(r, font=SANS, size=14.67, low=20):
    def line(cells, css=""):
        return f"<tr style='height:{low}px;{css}'>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
    head = line("序号 单号 客户 品名 发货地 目的地 数量 金额 状态 经办人 日期 备注".split(), "background:#e6efe9;font-weight:600")
    rows = (line((i + 1, f"DD{r.randint(100000, 999999)}", r.choice(FIRMS), r.choice(GOODS), r.choice(CITIES), r.choice(CITIES), r.randint(1, 900), f"{r.randint(100, 99999):,}.00",
                  r.choice(list(STATES)), r.choice(PEOPLE), r.day(), r.title(6, 20))) for i in range(60))
    return page(box("background:#217346;color:#fff;padding:6px 16px;font-size:12px", "十二月发货登记.xlsx - 已保存"), box("background:#f3f2f1;padding:12px 16px;font-size:12px", words("margin-right:18px", MENU[:22])),
                f"<table style='border-collapse:collapse;font:{size}px {font}'>{head}{''.join(rows)}</table>")


def document(r):
    parts = "".join(f"<h3 style='font:600 19px {SANS};margin:12px 0 6px'>{n}、{r.title(5, 12)}</h3><p>{r.sentences(3)}</p><p>{r.sentences(2)}</p>" for n in "一二三四")
    return page(box("background:#185abd;color:#fff;padding:6px 16px;font-size:12px", "活动方案（第三稿）.docx - Word"), box("background:#f3f2f1;padding:12px 16px;font-size:12px", words("margin-right:18px", MENU[:22])),
                box(f"width:794px;margin:16px auto;padding:60px 80px;background:#fff;font:14px/1.7 {SONG}", f"<h1 style='font:600 24px {SANS};text-align:center'>{r.title(7, 14)}</h1>", parts), ground="#e6e6e6")


def code(r):
    lines = []
    for i in range(46):
        text = r.choice([f"<span style='color:#6a9955'># {r.title(5, 22)}</span>", f"    print(<span style='color:#ce9178'>\"{r.title(4, 14)}\"</span>)", f"<span style='color:#569cd6'>def</span> load_{r.choice(['rows', 'price', 'stock'])}(path, limit={r.randint(1, 99)}):",
                         f"    total = total + rows[{r.randint(0, 9)}]", ""])
        lines.append(f"<div><span style='display:inline-block;width:46px;color:#858585'>{i + 1}</span>{text}</div>")
    files = (box("padding:1px 20px", f) for f in "使用说明.md main.py 数据样例.csv utils.py 部署步骤.txt config.json 测试报告.xlsx README.md".split())
    return page(box("background:#323233;padding:6px 14px;font-size:12px", words("margin-right:16px", "文件(F) 编辑(E) 选择(S) 查看(V) 转到(G) 运行(R) 终端(T)".split())),
                box("display:flex", box("width:240px;height:100vh;background:#252526;font-size:13px;padding-top:8px", *files), box("padding:8px 12px;font:14px/19px Consolas,'Microsoft YaHei',monospace;white-space:pre", *lines)),
                ground="#1e1e1e", ink="#d4d4d4")


def files(r):
    kinds = ["Microsoft Excel 工作表", "Microsoft Word 文档", "PDF 文档", "文件夹", "图片文件", "压缩文件"]
    rows = (box("display:flex;height:22px", box("width:430px", r.title(4, 16).replace("，", ""), r.choice([".xlsx", ".docx", ".pdf", "", "（最终版）.docx"])), box("width:170px;color:#6d6d6d", r.day().replace("-", "/"), " 14:0", r.randint(1, 9)),
                box("width:210px;color:#6d6d6d", r.choice(kinds)), box("color:#6d6d6d", r.randint(1, 9000), " KB")) for _ in range(38))
    side = (box("padding:4px 22px", t) for t in "主文件夹 桌面 下载 文档 图片 音乐 视频 此电脑 数据盘 网络 合同扫描件 客户往来 月度报表".split())
    return page(box("background:#eef4f9;padding:9px 16px", "年终资料"), box("padding:9px 16px;border-bottom:1px solid #e5e5e5", "此电脑 › 数据盘 › 项目 › 年终资料"),
                box("display:flex", box("width:230px;padding-top:8px", *side), box("padding-top:8px", *rows)), size=12)


def orders(r):
    menu = (box(f"padding:11px 24px;background:{'#409eff' if i == 2 else 'none'}", t) for i, t in enumerate("工作台 客户管理 订单管理 仓库管理 财务结算 统计报表 系统设置 操作日志".split()))
    fields = (box("display:flex;width:33%;margin-bottom:14px", box("width:90px;text-align:right;padding:4px 12px 0 0;color:#606266", a), box("border:1px solid #dcdfe6;border-radius:4px;width:220px;height:32px;padding:4px 12px;font-size:13px", b))
              for a, b in (("客户名称", r.choice(FIRMS)), ("经办人", r.choice(PEOPLE)), ("发货地", r.choice(CITIES)), ("目的地", "请选择目的地"), ("下单日期", r.day()), ("备注", r.title(4, 9))))
    rows = []
    for _ in range(20):
        state = r.choice(list(STATES))
        label = f"<span style='color:{STATES[state]};border:1px solid {STATES[state]};border-radius:4px;padding:1px 7px;font-size:12px'>{state}</span>"
        rows.append("<tr style='height:38px'>" + "".join(f"<td>{c}</td>" for c in (f"DD{r.randint(100000, 999999)}", r.choice(FIRMS) + "有限公司", r.choice(GOODS), r.choice(CITIES), r.choice(PEOPLE), r.day(), label, r.title(5, 13), "查看 编辑 删除")) + "</tr>")
    buttons = "".join(f"<span style='background:{c};color:{i};border:1px solid #dcdfe6;border-radius:4px;padding:7px 18px;margin-right:10px;font-size:13px'>{t}</span>" for t, c, i in (("查询", "#409eff", "#fff"), ("重置", "#fff", "#606266"), ("导出", "#67c23a", "#fff")))
    return page(tabs(r), box("display:flex;height:100vh", box("width:200px;background:#304156;color:#bfcbd9", *menu),
                             box("flex:1;padding:16px", box("display:flex;flex-wrap:wrap", *fields), box("margin-bottom:16px", buttons), f"<table style='border-collapse:collapse;color:#606266'>{''.join(rows)}</table>")))


def settings(r):
    items = (("屏幕", "亮度、夜间模式、缩放与布局"), ("声音", "音量、输入设备、输出设备"), ("通知", "来自应用和系统的提醒、请勿打扰"), ("电源", "睡眠时间、电池用量、节能模式"), ("存储", "剩余空间、清理建议、驱动器"),
             ("多任务", "窗口贴靠、虚拟桌面、任务切换"), ("剪贴板", "历史记录、跨设备同步、清空"), ("关于", "设备规格、重命名、系统版本"))
    left = (box("padding:8px 18px", t) for t in "系统 蓝牙和其他设备 网络和互联网 个性化 应用 账户 时间和语言 辅助功能 隐私和安全性 系统更新".split())
    return page(box("display:flex;gap:40px;padding:30px", box("width:280px", *left), box("width:900px", box("font-size:28px;font-weight:600", "系统"),
                                                                                        *(box("border:1px solid #e5e5e5;border-radius:4px;padding:9px 20px;margin-bottom:4px", a, box("font-size:12px;color:#5d5d5d", b)) for a, b in items))), ground="#f3f3f3")


def calendar(r):
    colors = "#d50000 #0b8043 #039be5 #7986cb #f4511e #8e24aa".split()
    def day(i):
        labels = (box(f"background:{r.choice(colors)};color:#fff;font-size:12px;line-height:18px;border-radius:4px;padding:0 6px;margin:2px 4px;overflow:hidden;white-space:nowrap", r.randint(8, 18), ":30 ", r.title(3, 10)) for _ in range(r.randint(0, 5)))
        return box("border:1px solid #e0e0e0;height:18vh;overflow:hidden", box("text-align:center;font-size:12px", i % 31 + 1, "日"), *labels)
    return page(box("padding:10px 20px;font-size:20px", "<b>日历</b> 2026年12月"), box("display:grid;grid-template-columns:repeat(7,1fr)", *map(day, range(35))))


def chat(r, dark=False):
    pane, side, them, me = ("#111111", "#232323", "#2c2c2c", "#3eb575") if dark else ("#f5f5f5", "#e9e9e9", "#ffffff", "#95ec69")
    ink = "#e8e8e8" if dark else "#191919"
    left = (box("display:flex;gap:10px;padding:10px 14px", box(f"width:36px;height:36px;border-radius:4px;background:hsl({r.randint(0, 360)} 40% 60%)"), box("", r.choice(PEOPLE), box("font-size:12px;color:#999", r.title(4, 11)))) for _ in range(13))
    said = (box(f"display:flex;margin:14px 24px;justify-content:{'flex-end' if mine else 'flex-start'}", box(f"max-width:60%;border-radius:6px;padding:8px 12px;background:{me if mine else them};color:{'#191919' if mine else ink}", r.title(3, 34)))
            for mine in (r.random() < .5 for _ in range(12)))
    return page(box("display:flex;height:100vh", box(f"width:260px;background:{side}", *left), box("flex:1", box("padding:12px 24px;font-size:16px;border-bottom:1px solid #8883", r.choice(PEOPLE)), *said)), ground=pane, ink=ink)


def slides(r):
    lines = (box(f"font-size:{px}px;margin:{px // 2}px 0", "· ", r.title(6, 17)) for px in (40, 34, 30, 42, 28))
    return page(box("padding:60px 110px", box("font-size:72px;font-weight:700;color:#1f3864", r.title(6, 10)), box("font-size:26px;color:#7f7f7f", r.day(), " 汇报人：", r.choice(PEOPLE)), *lines),
                box("position:absolute;right:110px;top:300px;width:420px;height:400px;background:#1f3864;color:#fff;padding:40px;font-size:52px;line-height:1.5", r.title(5, 9), box("font-size:88px;font-weight:700", "三万件")))


# ---- no plain background, and no Chinese ---------------------------------------------------------
def scenery(seed: int, w: int, h: int) -> str:
    """Something like a photograph: soft shapes, and many small hard edges."""
    r = random.Random(seed)
    img = Image.frombytes("RGB", (24, 16), bytes(r.randrange(30, 220) for _ in range(24 * 16 * 3))).resize((w, h), Image.Resampling.BICUBIC)
    d = ImageDraw.Draw(img)
    for _ in range(2400):
        x, y, s = r.randrange(w), r.randrange(h), r.randrange(3, 26)
        d.ellipse((x, y, x + s, y + s * r.uniform(.3, 1.4)), fill=tuple(max(0, min(255, v + r.randrange(-60, 60))) for v in img.getpixel((x, y))))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def video(r):
    edge = "text-shadow:0 0 2px #000,1px 1px 1px #000,-1px -1px 1px #000"
    flying = (box(f"position:absolute;left:{r.randint(0, 1100)}px;top:{20 + 36 * i}px;font-size:{r.choice([18, 22, 25])}px;font-weight:600;white-space:nowrap;{edge}", r.title(4, 12)) for i in range(10))
    more = (box("padding:7px 0;color:#e3e5e7", r.title(8, 19), box(GREY, r.choice(PEOPLE), " ", r.randint(1, 90), "万次观看")) for _ in range(12))
    return page(tabs(r, dark=True), box("display:flex", box(f"position:relative;width:1400px;height:788px;color:#fff;background:url({scenery(5, 1400, 788)})", *flying,
                                                            box(f"position:absolute;bottom:50px;width:100%;text-align:center;font-size:30px;font-weight:600;{edge}", r.title(8, 15))), box("padding:14px 24px", *more)), ground="#17181a")


def english(r):
    def icon(px):
        return f"<span style=\"font:{px}px 'Segoe Fluent Icons','Segoe MDL2 Assets';margin:0 9px\">&#x{r.randrange(0xE700, 0xE8FF):X};</span>"
    ribbon = (box("display:inline-block;text-align:center;margin:0 8px;font-size:12px", icon(20), "<br>", w) for w in "Paste Cut Copy Bold Italic Font Styles Find Replace Merge Wrap Sort Filter Sum Fill Clear Comments Share".split())
    rows = "".join("<tr>" + "".join(f"<td>{r.choice(['Pending', 'Released', 'On hold', 'Paid', f'INV-{r.randint(1000, 9999)}', f'{r.randint(1, 9999):,}.50', 'Houston', 'Savannah'])}</td>" for _ in range(12)) + "</tr>" for _ in range(36))
    return page(box("background:#f3f2f1;padding:8px", *ribbon), box("background:#f3f2f1;padding:4px", *(icon(14) for _ in range(60))), f"<table style='border-collapse:collapse'>{rows}</table>")


PAGES = {"news": news, "search results": search, "shop": shop, "comments, dark": comments, "sheet": sheet, "sheet, SimSun 11pt": lambda r: sheet(r, SONG, 14.67, 19),
         "sheet, SimSun 9pt": lambda r: sheet(r, SONG, 12, 16), "document": document, "code, dark": code, "files": files, "orders": orders, "settings": settings, "calendar": calendar,
         "chat": chat, "chat, dark": lambda r: chat(r, True), "slide": slides, "video": video, "English sheet": english}


def all_pages() -> dict[str, str]:
    return {name: draw(Writer(name)) for name, draw in PAGES.items()}
