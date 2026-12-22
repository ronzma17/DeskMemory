"""Normalize text so OCR output and search queries look the same.

OCR adds or drops spaces unpredictably ("铁 + 玻璃" vs "铁+玻璃", "海 运"),
mixes full-width and half-width characters ("：" vs ":", "５％" vs "5%"),
and screens mix Traditional and Simplified Chinese ("國際物流" vs "国际物流").
We run the SAME function on stored text and on the user's query, so both
sides end up in the same shape and substring search works.
"""
from __future__ import annotations

import re
import unicodedata

from opencc import OpenCC

# Traditional -> Simplified. Loaded once: building the converter reads its
# dictionaries from disk, which is slow; converting text afterwards is fast.
_T2S = OpenCC("t2s")


def _can_change(converter: OpenCC) -> frozenset[str]:
    """Characters without which the converter returns its input: the ones it lists on their
    own, plus the start of the few phrases without any (such as 沈船 -> 沉船). Most screens are
    Simplified already and never need to go through the converter, which is slow."""
    words = {k: v for _, _, entries in converter.dict_cache.values() for k, v in entries.items()}
    alone = {k for k in words if len(k) == 1}
    return frozenset(alone | {k[0] for k, v in words.items() if k != v and alone.isdisjoint(k)})


_TRADITIONAL = _can_change(_T2S)

# CJK characters and CJK punctuation.
_CJK = r"⺀-鿿　-〿豈-﫿"
# ASCII punctuation (after NFKC, full-width ones like ：％（ become these).
_PUNCT = re.escape("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")

_SPACE_AROUND_PUNCT = re.compile(rf"[ \t]*([{_PUNCT}])[ \t]*")
_SPACE_NEXT_TO_CJK = re.compile(rf"(?<=[{_CJK}])[ \t]+|[ \t]+(?=[{_CJK}])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")


# Small characters often come back in two halves: "亻尔好" for 你好, "氵肖息" for 消息 (12-21: 171 times 你 on
# 99 drawn pages). The left halves never stand alone in real text, so the two can be put together again.
# After each left half: right half, character, right half, character ...
_HALVES = {
    "亻": "尔你故做牛件介价寸付子仔可何立位十什共供壬任门们也他言信主住木休乍作更便昔借专传呆保建健圭佳弋代申伸氐低两俩白伯中仲又仅乃仍火伙旦但弗佛列例则侧谷俗直值扁偏亭停俞偷象像尤优仑伦分份本体衣依足促到倒崔催曾僧义仪尚倘山仙巴把尝偿笮作",
    "扌": "巴把隹推是提台抬比批叟搜非排丁打戈找安按立拉妾接召招少抄斤折支技合拾殳投包抱旦担石拓兆挑奂换奄掩军挥屋握苗描及扱寺持旨指圭挂共拱卓掉受授广扩白拍户护爪抓夫扶口扣丸执亢抗巨拒斥拆氐抵当挡齐挤居据高搞罙探妄接莫模",
    "氵": "肖消带滞巷港工江每海可河青清中冲去法舌活皮波胡湖先洗夜液则测由油也池主注台治羊洋气汽干汗十汁兆洮酉酒良浪度渡朝潮曼漫寅演票漂鱼渔目泪永泳尼泥包泡少沙戋浅张涨罙深原源衮滚斩渐殳没聿津昷温告浩炎淡又汉匚汇帚滞舀清",
    "忄": "夬快青情生性亡忙白怕光恍每悔不怀贯惯董懂曼慢兑悦合恰乙忆艮恨圣怪昔惜几机才材",
    "讠": "舌话射谢斤诉斥诉旬询隹谁卖读兑说青请寺诗亥该川训己记午许人认只识井讲吾语果课若诺周调上让方访平评殳设正证十计丁订式试司词仑论羊详吴误炎谈宜谊义议成诚乍诈孔讯",
    "纟": "卖续勺约合给且组及级工红冬终吉结己纪圣经泉线责绩充统少纱分纷内纳氐纸田细只织召绍隹维宗综宿缩方纺歪经",
    "钅": "昔错艮银十针中钟戋钱失铁同铜占钻肖销令铃竟镜建键秀锈",
    "彳": "寺待艮很聿律主往正征切彻见视",
    "阝": "东陈可阿车阵完院人队日阳月阴方防付附余除示际介阶艮限击陆佥险",
    "饣": "反饭官馆交饺包饱欠饮并饼",
    "礻": "申神见视兄祝止祉土社畐福贝视当档",
    "衤": "卜补当裆库裤",
    "冫": "欠次令冷夬决隹准水冰东冻争净京凉咸减马冯兄况",
    "犭": "句狗苗猫者猪王狂师狮良狼虫独",
}
# And right halves that never do: 夕卜 for 外 (every third time in large letters), 由阝 for 邮. Before each: left half, character ...
_ENDS = {
    "卜": "夕外攵处",
    "阝": "由邮交郊关郑头郑者都令邻咅部良郎享郭君郡",
    "刂": "另别至到禾利歹列乘剩亥刻害割居剧半判仓创冈刚戈划贝则舌刮齐剂肖削录剥杀刹干刊",
    "攵": "娄数每敏古故正政孝教方放己改交效求救贝败苟敬",
    "厶": "禾私", "火": "禾秋", "斤": "思斯亲新", "小": "孑孙", "寸": "圭封", "单": "弓弹", "卩": "E印", "L": "丿儿",
}
_JOINED = {left + pairs[i]: pairs[i + 1] for left, pairs in _HALVES.items() for i in range(0, len(pairs), 2)}
_TWO_HALVES = re.compile("|".join([f"[{''.join(_HALVES)}][\u3400-\u9fff]", *(
    # 由阝东 is 由陈
    f"[{pairs[::2]}]{right}" + (f"(?![{_HALVES[right][::2]}])" if right in _HALVES else "") for right, pairs in _ENDS.items())]))
_JOINED.update({pairs[i] + right: pairs[i + 1] for right, pairs in _ENDS.items() for i in range(0, len(pairs), 2)})
_HALF = frozenset(_HALVES) | frozenset("卜刂攵厶卩禾斤孑圭弓丿囗乙")
# A stroke and a frame that are no characters of today: 女丿 is 女儿, 门囗 is 门口. (丿玉 is known to talks.py as 元宝.)
# And at 125% display scaling every third 公司 is /乙司.
_FRAGMENTS = {"丿": "儿", "囗": "口", "四丿": "四川", "/乙司": "公司", "乙戋司": "公司"}
_FRAGMENT = re.compile("四丿|丿(?![G宝寶玉])|囗|/乙司|乙戋司")


def normalize(text: str) -> str:
    # 1) Full-width -> half-width: "：" -> ":", "５" -> "5", "（" -> "(".
    text = unicodedata.normalize("NFKC", text)
    # 1b) Traditional -> Simplified: "國際物流" -> "国际物流". Search for either, find both.
    # OpenCC's t2s rules have no ASCII substitutions and the converter
    # splits at whitespace. Skip every line it can't change even on a mixed-
    # language screen, preserving all separators. No OCR text is cached.
    if not text.isascii():
        text = "\n".join(line if _TRADITIONAL.isdisjoint(line) else _T2S.convert(line)
                         for line in text.split("\n"))
    # 2) No spaces around punctuation: "铁 + 玻璃" -> "铁+玻璃", "562 - 951" -> "562-951".
    text = _SPACE_AROUND_PUNCT.sub(r"\1", text)
    # 3) No spaces next to Chinese: "海 运 提 单" -> "海运提单".
    text = _SPACE_NEXT_TO_CJK.sub("", text)
    if not text.isascii() and not _HALF.isdisjoint(text):
        text = _TWO_HALVES.sub(lambda m: _JOINED.get(m[0], m[0]), text)
        text = _FRAGMENT.sub(lambda m: _FRAGMENTS[m[0]], text)
    # 4) Collapse leftover runs of spaces (English keeps single spaces: "Wood bed").
    return _MULTI_SPACE.sub(" ", text)
