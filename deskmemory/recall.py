"""Which memories does this question need? Decided on this computer, before anything is sent.

A memory is picked when it shares telling words with the question ("passport"), is about somebody in
it ("my mum", "Dana"), or belongs to a subject the question touches: "where shall we eat" needs what
people can't eat and where you live, though not one word is the same. SUBJECTS holds that knowledge.
How the user wants to be answered and pinned memories always go along. The AI can ask for more with
recall_memories (server/memory_scope.py). tests/test_recall.py measures how well this works.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .subjects import SUBJECTS
from .textnorm import normalize

MAX_PICKED = 40            # besides pinned ones and how to answer
MAX_TOKENS = 2500
ALL_TOKENS = 4000          # "what do you know about me"
ENOUGH = 1.5               # score a memory needs when the question is about the user's own life
ENOUGH_GENERAL = 2.6       # ... and when it could be anybody's ("what does this word mean")

# People by what they are to the user, so 我妈, 母亲 and "mum" are one person.
PEOPLE = {
    "mother": "妈妈 我妈 老妈 母亲 妈 mom mother mum mama",
    "father": "爸爸 我爸 老爸 父亲 爸 dad father papa",
    "parents": "爸妈 父母 parents",
    "wife": "老婆 太太 妻子 媳妇 爱人 wife", "husband": "老公 丈夫 husband",
    "partner": "男朋友 女朋友 男友 女友 对象 未婚妻 未婚夫 boyfriend girlfriend partner fiance fiancee",
    "son": "儿子 son", "daughter": "女儿 闺女 daughter", "child": "孩子 小孩 娃 宝宝 kid kids child children",
    "brother": "哥哥 弟弟 我哥 我弟 brother", "sister": "姐姐 妹妹 我姐 我妹 sister",
    "grandmother": "奶奶 外婆 姥姥 grandmother grandma", "grandfather": "爷爷 外公 姥爷 grandfather grandpa",
    "cousin": "表哥 表弟 表姐 表妹 堂哥 堂弟 堂姐 堂妹 cousin*", "aunt": "阿姨 姑姑 小姨 舅妈 婶婶 aunt auntie",
    "uncle": "叔叔 舅舅 姑父 uncle", "neighbor": "邻居 neighbor* neighbour*", "classmate": "同学 classmate*",
    "in-law": "丈母娘 岳母 岳父 婆婆 公公 mother-in-law father-in-law", "niece": "侄女 外甥女 niece", "nephew": "侄子 外甥 nephew",
    "friend": "~(?<![男女])朋友 闺蜜 好友 friend friends", "roommate": "室友 roommate* flatmate*",
    "boss": "领导 上司 主管 老板 boss supervisor manager principal", "colleague": "同事 coworker* colleague* teammate*",
    "client": "客户 client* customer*", "supplier": "供应商 supplier*", "apprentice": "徒弟 apprentice*",
    "landlord": "房东 landlord*", "agent": "经纪人 agent", "teacher": "班主任 老师",
    "cat": "猫 猫咪 英短 美短 cat cats kitten",
    "dog": "狗 狗狗 金毛 柯基 泰迪 边牧 哈士奇 拉布拉多 柴犬 博美 法斗 dog dogs puppy collie retriever terrier poodle", "pet": "宠物 pet pets",
    "tortoise": "乌龟 tortoise turtle", "fish": "孔雀鱼 金鱼 鱼缸 aquarium guppies goldfish",
}
_PETS = frozenset(("cat", "dog", "pet", "tortoise", "fish"))
_FAMILY = frozenset(("mother", "father", "parents", "wife", "husband", "partner", "son", "daughter", "child", "grandmother",
                     "grandfather", "in-law"))
# About the person and nobody else. Where the neighbour keeps the key matters to everybody.
_TRAITS = frozenset("diet taste allergies drinks health medicine body clothes beauty sleep sports job study language self movies music books "
                    "games devices routine".split())
# A question about the first is also about the second.
_INCLUDES = {"parents": ("mother", "father"), "mother": ("parents",), "father": ("parents",), "child": ("son", "daughter"),
             "son": ("child",), "daughter": ("child",), "pet": tuple(_PETS), "wife": ("partner",), "husband": ("partner",),
             "partner": ("wife", "husband")}
_SURNAMES = ("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏窦章云苏潘葛范彭鲁韦马苗方俞任袁柳史唐"
             "费薛雷贺倪汤滕殷罗毕郝邬安常乐于傅皮卞齐康伍余元顾孟黄和穆萧尹姚邵湛汪祁毛狄米贝明臧计成戴宋庞熊纪舒屈项祝董梁杜阮蓝"
             "季贾路江童颜郭梅盛林钟徐邱骆高夏蔡田樊胡凌霍虞万柯卢莫房解丁宣邓洪包左石崔吉龚程邢裴陆荣翁荀甄曲封储靳段焦谷车侯全班"
             "宁仇甘武符刘景詹龙叶白鄂池乔阴翟谭姬申冉桑桂牛寿尚温庄晏柴阎连习向古易慎戈廖曾关聂岳")
_NOT_NAMES = re.compile("高血|高中|高考|高兴|方便|周[一二三四五六日末]|安排|成[都绩]|金[融鱼]|常[常去]|白[天色]|黄色|毛衣|牛[奶肉]|马上|"
                        "时间|路上|夏天|项目|严重|于是|习惯|向来|全[家职部]|明[年天]|车[位子]|和我|和他|解决|计划|包[括饺]|平时|"
                        "任[何务]|包子|米饭|米面|皮肤|苏州|温州|江[苏西]|连[续锁]|关[系节]")

# Too common to say anything on their own.
_STOP_WORDS = frozenset("""a an the and or but if of in on at to for from by with about as is are was were be been am do does did
doing done have has had having i me my mine we us our you your he him his she her it its they them their this that these those
what which who whom when where why how can could should would will shall may might must not no yes so than then there here
some any all each other more most much many very just also only too own same again once user user's users one two three get gets
got go goes going make makes made need needs want wants like likes prefer prefers use uses using know think tell give take help
please thing things way good best better new old time times day days week weeks month months year years today tomorrow tonight
now next last let me's i'm i've i'd it's don't doesn't up out over into off before after between through during per really still
recommend suggest idea ideas long short big small first right left lot bit something anything everything someone called named
write find show plan planning start starts keep look work works working people person live lives living stay come comes bring
home place places currently usually involve involves involving include includes including enjoy enjoys love loves hate hates
dislike dislikes avoid avoids often always never every both around under within while because""".split())
_CALENDAR = re.compile(r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?|january|february|march|april|may|june|july|august|september|"
                       r"october|november|december|morning|afternoon|evening|night|周[一二三四五六日天]|星期.|月[初底]|上午|下午|晚上")
_STOP_PAIRS = frozenset("""什么 怎么 哪里 哪个 哪些 哪天 多少 可以 能不 不能 不要 要不 是不 有没 没有 还有 还是 就是 不是 这个 那个 这些 那些 这样
那样 我们 你们 他们 自己 帮我 给我 我的 你的 他的 她的 告诉 一下 一个 一些 一点 一直 一起 有什 么时 时候 么样 怎样 怎办 么办 比较 较好 合适
适合 推荐 建议 觉得 应该 需要 想要 喜欢 知道 现在 今天 明天 昨天 今晚 早上 中午 周末 最近 以后 之前 之后 开始 东西 事情 问题
出来 起来 下来 过来 回来 来着 吃什 看什 做什 买什 听什 玩什 么好 好吃 好看 好的 为什 因为 所以 如果 但是 不过 或者 然后 这么 那么 用户 目前
时间 每天 每周 每月 每年 一次 两次 一天 两天 几天 左右 大概 准备 打算 计划 想去 去哪 哪去 点什 是什 有点 不太 不好 很多 更好 最好 一般 主要
正在 已经 快到 到了 要送 么说 怎说 有啥 啥办 点啥 行不 不行 可不 要什 注意 意思 介绍 地方 人家 家里 在家 公司 工作 我是 他是 她是 你是
下个 上个 这周 下周 上周 这次 上次 下次 前要 要提 提前 怎选 么选 哪种 种好 要几 几点 么做 有哪 出门 门要 出去 天出 多大 大了 今年 明年 去年""".split())
# Grammar: a pair with one of these says less.
_GRAMMAR = frozenset("的一是不了在人有我他她它这那个们中来上下以说要就出会可也你对而子得于着过后里所么去都同还只从但因如很最被把与及或即"
                     "且其些哪几怎样谁什吗呢吧啊呀哦嘛咱俺让给跟和到为将又再更太多能应该想请帮叫每前")
_COMMON = _GRAMMAR | frozenset("大国地时生自之年发作用道行然家种事成方经法学现当没动面起看定天分进好小部主理心本前开实日者意无力长"
                               "机十第公此已工使情明性知全三关点正外两高间由问重并物手向头文体美相见利二等产新己制身果加月话合回特代内"
                               "信表化老给位次度门任常先通教原声提立比员解名真论处走各入口认条平系气题活别打变四总何数安少报才结反受目"
                               "量感建务做接必场件计管期市直指许统区保至形便空决五六七八九零百千万岁号块张遍周觉喜欢吃喝玩穿爱今昨早"
                               "晚午夜色式类找买卖带拿啥忙差快慢完办次半")

_GENERAL = re.compile(
    r"是什么意思|什么是|是什么$|是哪(?:里|国|一?[天座个位年])|为什么(?!我)|谁(?:发明|写|画|是)|翻译|换算|等于|换成|多远|多高|多大|阶乘|讲个|"
    r"多少度|\d\s*[%*x×÷+/]|的 ?\d+%|通顺|语气|"
    r"\b(?:who (?:wrote|won|invented|painted|discovered|is|was)|what(?:'s| is| are| does)(?! (?:my|on|our|going|wrong|up|with|happening))|how (?:do|does) [\w ]+ works?|"
    r"translate|convert|define|meaning|synonym|plural|rewrite|fix the grammar|haiku|poem|difference between|regex|capital of)\b", re.I)
# Advice is for somebody, also when the question doesn't say "me": "What are some good hotels in Tokyo?"
_ADVICE = re.compile(r"推荐|建议|适合|合适|值得|好用|好吃|好玩|哪个好|怎么选|选哪|\b(?:recommend\w*|suggest\w*|advice|ideas?|tips|options?|choices|"
                     r"best|good|great|nice|must|top|should|worth)\b", re.I)
_MINE = re.compile(r"我|咱|俺|\b(?:i|i'm|i've|my|me|we|our|us|mine)\b", re.I)
_MYSELF = re.compile(r"我(?:自己)?(?:能|可以)(?:不能|不可以)?(?:吃|喝|用)|能不能(?:吃|喝)|可不可以(?:吃|喝)|"
                     r"(?:吃|喝).{0,8}(?:行不行|行吗|可以吗|能行吗|没事吧|有事吗)|(?:可以|能)(?:吃|喝).{0,8}吗|\b(?:can|may) i (?:eat|have|drink|take)\b|\bi can (?:actually )?eat\b", re.I)
_ALL = re.compile(r"(?:知道|记得|记住|了解)(?:了)?我(?:的)?(?:些)?(?:什么|哪些|多少)|你对我(?:有)?(?:什么|哪些|多少)?.{0,3}(?:了解|印象|记忆)|"
                  r"你都?(?:知道|记得|记住)(?:了)?(?:些)?(?:什么|哪些)|"
                  r"what (?:do|did) you (?:know|remember) about me\b|everything you (?:know|remember)|what do you remember\b", re.I)
_QUOTED = re.compile(r"[:：]\s*[^:：\n]{6,}$|[\"“「『][^\"”」』]{4,}[\"”」』]|'[^']{12,}'", re.S)
_ABOUT_TEXT = re.compile(r"翻译|润色|改写|修一下|通顺|语法|校对|这句|这段|translate|rewrite|rephrase|proofread|grammar|this (?:sentence|paragraph|text)",
                         re.I)


def _pattern(words: str):
    if not words.strip():
        return None
    parts, latin = [], []
    for word in words.split():
        if word[0] == "~":
            if "@" not in word:
                parts.append(word[1:].replace("_", " "))
        elif re.search(r"[\u3400-\u9fff]", word):
            parts.append(re.escape(word))
        else:
            latin.append(re.escape(word.replace("-", "_")).replace(r"\*", r"\w*").replace("_", " "))
    if latin:
        parts.append(r"(?<![a-z0-9])(?:" + "|".join(latin) + r")(?![a-z0-9])")
    return re.compile("|".join(parts))


_IN_MEMORY = {k: p for k, (words, _, _) in SUBJECTS.items() if (p := _pattern(words))}
_IN_QUESTION = {k: p for k, (_, words, _) in SUBJECTS.items() if (p := _pattern(words))}
# "What is there to do in Dubai?": needs the original capital letters.
_IN_A_PLACE = {k: re.compile(m[0][1:].replace("_", " ").replace("@", "[A-Z][a-z]+")) for k, (_, words, _) in SUBJECTS.items()
               if (m := [w for w in words.split() if w[0] == "~" and "@" in w])}
_ALSO = {k: [(a.rstrip("!"), 1.0 if a[-1] == "!" else .6) for a in also.split()] for k, (_, _, also) in SUBJECTS.items()}
_WHO = {k: _pattern(words) for k, words in PEOPLE.items()}
_RELATIONS = re.compile("|".join(p.pattern for p in _WHO.values()))


@lru_cache(maxsize=20_000)
def _plain(text: str) -> str:
    return " ".join(re.sub(r"(?<=[a-z])-(?=[a-z])", " ", normalize(str(text)).casefold().replace("’", "'")).split())


# A booking is not a book, a building not a build.
_NOUNS = frozenset("booking training meeting building wedding clothing evening morning spring string ceiling pudding dressing housing "
                   "during nothing something anything everything".split())


def _stem(word: str) -> str:
    """movie, movies -> mov; bake, baking -> bak; run, running -> run."""
    word = word.removesuffix("'s")
    if word in _NOUNS or word[:-1] in _NOUNS:
        return word.removesuffix("s")
    if len(word) > 4 and word.endswith(("ies", "es")):
        word = word[:-3 if word.endswith("ies") else -2]
    elif len(word) > 3 and word[-1] == "s" and word[-2] not in "sui":
        word = word[:-1]
    root = word[:-3] if len(word) > 5 and word.endswith("ing") else word[:-2] if len(word) > 4 and word.endswith("ed") else ""
    if root:
        doubled = len(root) > 3 and root[-1] == root[-2] and (root[-1] in "bdgmnprt" or len(root) > 5 and root[-1] == "l")
        word = root[:-1] if doubled else root
    if len(word) > 3 and word.endswith("ie"):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word[-1] in "eyi" else word


@lru_cache(maxsize=20_000)
def _words(plain: str) -> dict[str, float]:
    """The telling words of a plain text and how much each says: pairs of Chinese characters, rarer single
    ones, and other words without their endings."""
    found: dict[str, float] = {}
    plain = _RELATIONS.sub(" ", plain)             # people are matched as people
    for word in re.findall(r"[a-z0-9][a-z0-9'+#.-]*", plain):
        word = word.strip(".'-")
        if len(word) > 1 and word not in _STOP_WORDS and not re.fullmatch(r"\d{1,3}", word):
            found[_stem(word)] = .8 if _CALENDAR.fullmatch(word) else 1.6
            if model := re.match(r"[a-z]+\d+(?=[a-z])", word):               # A7M5: "my A7"
                found[model[0]] = 1.6
    for day in re.findall(r"(?<!\d)(\d{1,2}) ?(?:号|日|th\b|st\b|nd\b|rd\b)", plain):
        found["day " + day] = 1.6
    for run in re.findall(r"[\u3400-\u9fff]+", plain):
        for i, (a, b) in enumerate(zip(run, run[1:])):
            pair = a + b
            if pair in _STOP_PAIRS or a in _GRAMMAR and b in _GRAMMAR:
                continue
            if _CALENDAR.fullmatch(pair):
                weight = .8
            elif a in _GRAMMAR or b in _GRAMMAR:
                weight = .6
            elif a in _COMMON and b in _COMMON:    # a word (周报) or two halves (在家|做饭)? A word stands alone somewhere.
                alone = (i == 0 or run[i - 1] in _GRAMMAR) and (i + 2 == len(run) or run[i + 2] in _GRAMMAR)
                weight = 1.5 if alone else .8
            else:
                weight = 1.6
            found[pair] = max(weight, found.get(pair, 0))
        for c in run:
            if c not in _COMMON:
                found.setdefault(c, .55)
    return found


@lru_cache(maxsize=20_000)
def _stems(plain: str) -> frozenset[str]:
    return frozenset(_stem(w.strip(".'-")) for w in re.findall(r"[a-z0-9][a-z0-9'+#.-]*", plain))


@lru_cache(maxsize=20_000)
def _cues(cues: str) -> tuple[tuple[str, tuple[str, ...], bool], ...]:
    """(cue, its stems when it isn't Chinese, whether it says enough by itself)."""
    out = []
    for cue in re.split(r"[,，、;；\n]+", _plain(cues)):
        cue = cue.strip()
        if re.search(r"[\u3400-\u9fff]", cue):
            if len(cue) > 1:
                out.append((cue, (), cue not in _STOP_PAIRS))
        elif cue:
            words = cue.split()
            out.append((cue, tuple(_stem(w) for w in words), len(words) > 1 or cue not in _STOP_WORDS))
    return tuple(dict.fromkeys(out))


@lru_cache(maxsize=20_000)
def _people(plain: str) -> frozenset[str]:
    return frozenset(k for k, p in _WHO.items() if p.search(plain))


@lru_cache(maxsize=20_000)
def subjects(text: str, kind: str = "", cues: str = "") -> frozenset[str]:
    """Which subjects a memory belongs to. `cues` are words the user might ask with, so they are read like
    a question; one of them alone ("check-up") doesn't decide."""
    plain = _plain(text)
    found = {k for k, p in _IN_MEMORY.items() if p.search(plain)}
    if cues:
        asked = _plain(cues)
        found |= {k for k, p in _IN_QUESTION.items() if len(set(p.findall(asked))) > 1}
    if kind == "project":
        found.add("projects")
    if "style" in found and ("writing" in found or kind in ("person", "other", "project") or _people(plain)):
        found.discard("style")                     # how to write e-mails, or how the boss talks, is not how to answer
    if _people(plain) & _PETS:
        found.add("pets")
    return frozenset(found)


_LEAD = re.compile(r"^(?:用户|我)?的?|^(?:the )?user's |^(?:the )?user |^my ")


def _owner(plain: str, names: dict[str, set[str]]) -> set[str]:
    """Whose fact this is, when not the user's: 妈妈血糖高, "Priya works nights". A trip *with* Priya is the user's."""
    start = _LEAD.sub("", plain, count=1)
    chinese = bool(re.match(r"[\u3400-\u9fff]", start))
    if chinese and start[0] in "和跟与陪给在想欠帮" or re.match(r"(?:has|have|lives|with|owes|works) ", start):
        return set()
    head = start[:5] if chinese else " ".join(start.split()[:3])
    return {who for who in _mentioned(head, names)
            if (head.find(who[1:]) if who[0] == "@" else _WHO[who].search(head).start() if _WHO[who].search(head) else 0) < 2 + 4 * (not chinese)}


_NAME = r"([\u3400-\u9fff]{2,3}|(?:Mr|Ms|Mrs|Dr)\.? ?[A-Z][a-z]+|[A-Z][a-zé]+(?: [A-Z][a-zé]+)?)"
_CALLED = re.compile(r"(?:^|[,，.。;；、\s和跟给找是])((?:[" + _SURNAMES + r"](?:总|姐|哥|工|叔|老师|经理|主任|医生|律师|教授))|[小老阿][" + _SURNAMES + "])")


@lru_cache(maxsize=20_000)
def _named(text: str) -> tuple[tuple[str, str], ...]:
    """(what they are to the user or "", their name) stated in a memory: "Wife is named Priya", 男朋友叫陈屿."""
    line = re.sub(r"([,;:)])(?=[A-Za-z])", r"\1 ", " ".join(normalize(str(text)).split()))
    out = []
    for who, words in PEOPLE.items():
        for word in words.split():
            if word[0] == "~":
                word = "朋友"
            if re.search(r"[\u3400-\u9fff]", word):
                for m in re.finditer(re.escape(word) + r"[,，]?\s*(叫做|名叫|叫|是|:)?\s*" + _NAME, line):
                    name = m[2]
                    if who == "friend" and line[max(0, m.start() - 1):m.start()] in ("男", "女"):
                        continue
                    if re.match(r"[\u3400-\u9fff]", name):
                        if _NOT_NAMES.match(name) or not (
                                m[1] and m[1] != "是" or name[0] in _SURNAMES + "小阿老" or name[1] in "姐哥总叔姨"):
                            continue
                        name = name[:2] if m[1] != "叫" or name[0] not in _SURNAMES else name
                    out.append((who, name.casefold()))
            else:
                w = re.escape(word).replace(r"\*", r"\w*")
                for m in re.finditer(rf"(?i:\b{w}\b),?(?: (?:is|was|are))?(?: (?:named|called))? {_NAME}", line):
                    out.append((who, re.sub(r"^(?:mr|ms|mrs|dr)\.? ?", "", m[1].casefold())))
                    if who == "child":             # "two kids, Mira (9) and Theo (6)"
                        out += [(who, x.casefold()) for x in re.findall(r"(?:and|,) ([A-Z][a-z]+)", line[m.end():])]
        for m in re.finditer(_NAME + r"是(?:我|用户)的?.{0,4}?(?:" + "|".join(
                re.escape(w) for w in words.split() if re.search(r"[\u3400-\u9fff]", w) and w[0] != "~") + "|\0)", line):
            out.append((who, m[1].casefold()[-3:]))
    for m in _CALLED.finditer(line):
        out.append(("", m[1]))
    for m in re.finditer(r"(?<![我户])姓([" + _SURNAMES + "])", line):       # 老板姓高: 高总, 老高
        who = next(iter(_people(_plain(line[:m.start()]))), "")
        out += [(who, x) for x in [a + m[1] for a in "老小"] + [m[1] + b for b in ("总", "姐", "哥", "工", "经理", "老师", "主任", "医生")]]
    if re.search(r"[\u3400-\u9fff]", line):        # "Dana 是客户": a capitalized word in a Chinese sentence is a name
        out += [("", w.casefold()) for w in re.findall(r"(?<![A-Za-z])[A-Z][a-z]{2,}(?![A-Za-z])", line)]
    else:
        out += [("", w.casefold()) for w in re.findall(r"(?<=[a-z,] )[A-Z][a-z]{2,}(?![A-Za-z])", line)
                if not _CALENDAR.fullmatch(w.casefold()) and w.casefold() not in _STOP_WORDS]
    return tuple(dict.fromkeys(out))


def tokens(text: str) -> int:
    """Roughly how many the AI counts."""
    chinese = len(re.findall(r"[\u3400-\u9fff]", text))
    return chinese + (len(text) - chinese) // 4 + 8


def _mentioned(plain: str, names: dict[str, set[str]]) -> set[str]:
    """Who a text is about: mother, client, @dana."""
    found = set(_people(plain))
    for name, who in names.items():
        if name in plain and (not name.isascii() or re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", plain)):
            found |= who | {"@" + name}
    return found


class _Question:
    def __init__(self, text: str, names: dict[str, set[str]]):
        plain = _plain(text)
        if _ABOUT_TEXT.search(plain):              # the text to work on is not about the user's life
            plain = _QUOTED.sub(" ", plain)
        if len(plain) > 700:
            plain = plain[:400] + " " + plain[-300:]
        self.plain, self.stems = plain, _stems(plain)
        self.words = _words(plain)
        self.people = _mentioned(plain, names)
        self.needs: dict[str, float] = {}
        for subject, pattern in _IN_QUESTION.items():
            if pattern.search(plain) or subject in _IN_A_PLACE and _ADVICE.search(plain) and _IN_A_PLACE[subject].search(str(text)):
                self.needs[subject] = 1.0
                for also, much in _ALSO[subject]:
                    self.needs.setdefault(also, much)
        self.named = bool(self.people)             # it is about somebody in particular
        if "family" in self.needs:
            self.people |= _FAMILY
        if "parents" in self.needs:
            self.people |= {"mother", "father", "parents"}
        for who in list(self.people):
            self.people.update(_INCLUDES.get(who, ()))
        self.pet = bool(self.people) and {w for w in self.people if w[0] != "@"} <= _PETS and any(w in _PETS for w in self.people)
        self.mine = bool(_MINE.search(plain) or self.people)
        self.myself = bool(_MYSELF.search(plain)) and not self.named
        self.general = bool(_GENERAL.search(plain)) and not self.mine and not _ADVICE.search(plain)


def _names(rows) -> dict[str, set[str]]:
    names: dict[str, set[str]] = {}
    for row in rows:
        for who, name in _named(row["text"]):
            names.setdefault(name, set())
            if who:
                names[name].add(who)
    return names


def _cued(q: _Question, cues: str) -> float:
    """How well the question fits the moments a memory was said to matter in."""
    sure = maybe = 0
    for cue, stems, enough in _cues(cues):
        if (q.stems.issuperset(stems) if stems else cue in q.plain):
            sure, maybe = sure + enough, maybe + (not enough)
    if not sure:
        return min(1.6, .8 * maybe)
    return 1.6 + min(1.0, .3 * (sure - 1) + .1 * maybe)


def _parts(q: _Question, row: dict, rarity, names) -> tuple[float, float, float]:
    """How much a memory shares with the question: words, people, subjects."""
    plain = _plain(row["text"])
    words = _words(plain)
    shared = min(4.0, sum(max(weight, words[w]) * rarity(w) for w, weight in q.words.items() if w in words))
    who = _mentioned(plain, names)
    called = {w for w in who if w[0] == "@" and (names[w[1:]] or not w.isascii())}
    about = (3.0 if any(w[0] == "@" for w in who & q.people) else
             0.0 if called and any(w[0] == "@" for w in q.people) else     # Theo, not Mira
             2.2 if who & q.people else 0.0)
    mine = subjects(row["text"], row.get("kind", ""), row.get("cues") or "") & q.needs.keys()
    topic = 0.0
    if mine:
        topic = 1.6 * max(q.needs[s] for s in mine) + .2 * (len(mine) - 1)
        others = {w for w in _owner(plain, names) if w[0] != "@" or names[w[1:]] or not w.isascii()} - (
            _PETS if "pets" in mine else {"pet"})
        if not about:
            if q.pet and "pets" not in mine:
                topic *= .3                        # what the cat eats is not about the family's dinner
            elif others and mine & _TRAITS and (q.myself or q.named or "diet" not in mine):
                topic *= .55                       # somebody else's, and the question is not about them
            elif q.named and mine <= {"occasions", "shopping"}:
                topic *= .55
    if row.get("cues"):
        topic = max(topic, _cued(q, row["cues"]))
    return shared, about, topic


def rank(question: str, rows: list[dict]) -> list[tuple[float, dict]]:
    """Every memory with how much the question needs it, best first. Of equals, the first in `rows`."""
    names = _names(rows)
    df: dict[str, int] = {}
    for row in rows:
        for w in _words(_plain(row["text"])):
            df[w] = df.get(w, 0) + 1

    def rarity(word):
        n = df.get(word, 0)
        return min(1.0, (3.5 / max(n, 1)) ** .4)

    q = _Question(question, names)
    out = []
    for row in rows:
        shared, about, topic = _parts(q, row, rarity, names)
        out.append((about + max(shared, topic) + .35 * min(shared, topic), row))   # "school": one reason, not two
    out.sort(key=lambda x: -x[0])
    return out


def pick(question: str, rows: list[dict], *, keep=()) -> list[dict]:
    """The memories to send with this question: how to answer, pinned ones, `keep` (ids that went along
    earlier in this chat, so a follow-up still has them), then the most relevant."""
    if not rows:
        return []
    always = [r for r in rows if r.get("pinned") or "style" in subjects(r["text"], r.get("kind", ""), r.get("cues") or "")]
    if _ALL.search(_plain(question)):
        chosen, limit, left = always + [r for r in rows if r not in always], len(rows), ALL_TOKENS
    else:
        general = _Question(question, _names(rows)).general
        enough = ENOUGH_GENERAL if general else ENOUGH
        ranked = rank(question, rows)
        chosen = always + [r for r in rows if r["id"] in keep and r not in always]
        chosen += [r for score, r in ranked if score >= enough and r not in chosen][:MAX_PICKED]
        limit, left = MAX_PICKED + len(always), MAX_TOKENS
    out = []
    for row in chosen[:limit]:
        size = tokens(row["text"])
        if size > left:
            break
        out.append(row)
        left -= size
    return out


def echoed(answer: str, question: str, rows: list[dict]) -> list[dict]:
    """The memories an answer gives away: it has telling words of theirs that the question didn't have."""
    said, asked = _words(_plain(answer)), _words(_plain(question))
    out = []
    for row in rows:
        own = [w for w, weight in _words(_plain(row["text"])).items() if weight >= 1.5 and w not in asked]
        hits = sum(w in said for w in own)
        if hits > 1 or hits and len(own) == 1:
            out.append(row)
    return out


_LIKES = re.compile(r"喜欢|讨厌|不爱|偏好|习惯用|最爱|\b(?:likes?|loves?|hates?|prefers?|dislikes?|favou?rite|rather)\b", re.I)
_PROJECT = re.compile(r"项目|在做|正在|计划|打算|准备|目标|上线|\b(?:project|working on|planning|launch\w*|goal|building)\b", re.I)


def kind(text: str) -> str:
    """Where a memory that the user typed in belongs: me, preference, person or project."""
    plain = _plain(text)
    if "style" in subjects(text):
        return "preference"
    if _owner(plain, _names([{"text": text}])):
        return "person"
    return "preference" if _LIKES.search(plain) else "project" if _PROJECT.search(plain) else "me"
