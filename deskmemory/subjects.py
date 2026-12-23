"""The parts of a person's life, and the words that belong to them. recall.py uses this to see that
"where shall we eat" needs what people can't eat and where the user lives, though not one word is the same.

subject: (words that put a memory in it, words of a question that needs it, other subjects that question
needs too: "home" a little, "home!" just as much). "word*" also matches longer words, "a_b" is two words
("wi-fi" too), "~" starts a regular expression. Chinese is written in simplified characters.
"""
from __future__ import annotations

_FOOD = ("吃 菜 餐 饭 点心 零食 蛋糕 甜品 甜点 夜宵 宵夜 早点 火锅 烧烤 食谱 食材 外卖 小吃 美食 特产 煲汤 坚果 饼干 面包 "
         "eat eating food foods dinner* lunch* breakfast* brunch supper recipe* restaurant* snack* meal* menu* dish dishes "
         "cuisine* dessert* picnic* potluck buffet* takeout takeaway bbq barbecue appetizer* granola street_food dining")
_COOKING = "厨 做饭 做菜 做顿 烤 煮 炒 炖 蒸 红烧 肉怎么做 cook cooks cooking bake* baking grill* roast* ingredient* grocer* for_dinner"
_FOODS = ("鱼 海鲜 虾 牛肉 猪肉 羊肉 鸡肉 鸡蛋 牛奶 奶制品 豆制品 花生 坚果 芒果 香菜 葱 蒜 内脏 水果 蔬菜 fish seafood shellfish meat beef pork "
          "chicken eggs dairy cheese milk nuts peanut* soy spinach mushroom* onion* garlic bread rice noodles smoothies vegetable* fruit*")
_NUTRITION = "蛋白质 营养 补铁 补钙 热量 nutrition* nutritious nutrient* protein fiber intake omega calcium healthy"
_THINGS_TO_DO = ("去玩 玩什么 怎么玩 好玩 景点 活动 户外 things_to_do what_to_do activit* adventur* outdoor* attraction* excursion* "
                 "explore sightseeing entertainment event events festival* ~something_(?:fun|to_do)")
_PLACE = r"~\b(?:in|to|around|visiting|visit)_@"        # "@": a name that starts with a capital letter

SUBJECTS = {
    "style": ("回答 回复我 答复 说话 大白话 术语 表情符号 emoji* 代码示例 代码范例 程式码范例 用中文 用英文 繁体 简体 "
              "answer answers reply replies response* explanation* bullet* concise filler jargon spelling code_example* "
              "叫我 叫他 叫她 大家叫 称呼 昵称 姓 goes_by call_me nickname name_is", "", ""),
    "writing": ("邮件 写信 语气 措辞 落款 署名 签名 email* letter* sign signs signature",
                "邮件 写信 回信 回复 短信 微信 消息 文案 通知 请假 道歉 感谢信 怎么跟 怎么说 怎么回 催 "
                "email* letter* message* note draft reply apolog*", ""),
    "job": ("公司 ~工作(?!消息|群) 上班 职位 岗位 经理 工程师 程序员 ~(?:是|当|做)(?:一?[名个位])?(?:老师|医生|护士|律师|会计) 设计师 运营 做产品 开店 小店 店铺 生意 创业 自由职业 办公 "
            "work works working job* career* teacher engineer developer nurse lawyer designer freelance* self-employed "
            "company startup business owner profession office* charge charges fee fees industry on-call on_call",
            "简历 面试 自我介绍 跳槽 找工作 换工作 入职 离职 辞职 涨薪 升职 职业 职场 述职 招聘 我的工作 报价 收费 团建 "
            "resume cv interview* career* job_offer job_opportunit* new_job next_job next_position my_job my_role employer* promotion raise "
            "performance_review my_review bio cover_letter hiring introduce_myself team_building offsite* workplace* open_office "
            "~\\bquote_(?:a|for|the|them|him|her) invoice* my_rate*", "projects"),
    "colleagues": ("领导 上司 主管 老板 同事 客户 供应商 徒弟 下属 boss manager supervisor coworker* colleague* client* supplier* "
                   "principal agent mentor teammate*",
                   "领导 上司 主管 老板 同事 客户 供应商 开会 会议 boss supervisor coworker* colleague* client* meeting*", ""),
    "projects": ("项目 正在 在做 在写 上线 上市 project* building launch",
                 "进度 进展 项目 优先 接下来 周报 月报 progress project* priorit* weekly_report status_update", ""),
    "routine": ("每周 每天 每晚 每月 每年 固定 休息 例会 每星期 三班 夜班 every weekly daily starts_at shift shifts",
                "安排 日程 有空 没空 有时间 作息 去不去 schedule calendar free_time am_i_free what's_on routine plan_my", ""),
    "leave": ("年假 请假 调休 休假 陪产假 产假 vacation_days days_off pto parental_leave annual_leave sick_leave",
              "年假 请假 调休 休假 放假 假期 陪产假 产假 ~假.{0,3}怎么[休请用] ~几天假 vacation_days days_off time_off pto leave_early "
              "annual_leave", ""),
    "occasions": ("生日 纪念日 结婚 在一起 birthday* anniversar* wedding married born",
                  "生日 纪念日 礼物 庆祝 祝福 送什么 送他什么 送她什么 birthday* anniversar* gift* present wedding* party celebrat*", ""),
    "diet": ("不吃 不能吃 只能吃 吃不了 忌口 ~(?<!猫毛)(?<!狗毛)(?<!花粉)(?<!尘螨)(?<!粉尘)(?<!青霉素)(?<!头孢)(?<!磺胺)(?<!阿司匹林)(?<!药)过敏 素食 吃素 清真 乳糖 麸质 血糖 糖尿病 痛风 "
             "牙不好 戒酒 vegetarian vegan halal kosher gluten coeliac celiac lactose "
             "~allerg\\w*(?!.{0,12}(?:bee|wasp|sting|cat|dog|pollen|dust|latex|penicillin|sulfa|aspirin|ibuprofen|antibiotic|medic)) "
             "doesn't_eat don't_eat ~(?:avoid|hate|dislike|can't_have)\\w*.{0,30}(?:food|meat|dairy|carb|sugar) keto plant_based diabet* insulin "
             "nut_free fasting " + _FOODS, _FOOD + " " + _COOKING + " " + _NUTRITION, "allergies!"),
    "taste": ("喜欢吃 爱吃 不喜欢吃 口味 粤菜 川菜 日料 火锅 香菜 ~辣(?!椒水) 甜食 吃面 折耳根 cuisine favorite_food likes_to_eat spicy food "
              "foods cilantro coriander flavor flavour " + _FOODS, _FOOD + " " + _COOKING, ""),
    "allergies": ("过敏 敏感 不耐受 allerg* sensitive_to sensitive_skin sensitivit* intoleran*",
                  "过敏 allerg* ingredient* safe_for_me", ""),
    "eating_out": ("餐厅 饭店 一餐 吃饭预算 restaurant* cafe*",
                   "去哪吃 哪里吃 哪儿吃 馆子 餐厅 饭店 订位 包间 推荐的店 聚餐 restaurant* cafe* brunch "
                   "~where.{0,60}(?:eat|dinner|lunch)", "home!"),
    "kitchen": ("烤箱 炸锅 电饭煲 微波炉 灶 铁锅 甜点 烘焙 做菜 oven stove pan air_fryer instant_pot recipe*",
                _COOKING + " 食谱 蛋糕 甜品 甜点 cake* recipe* dish dishes dinner_ideas", ""),
    "drinks": ("咖啡 茶 喝酒 戒酒 酒量 奶茶 低因 coffee tea teas alcohol wine beer sober caffeine decaf",
               "喝 咖啡 拿铁 美式 奶茶 饮料 ~酒(?!店|吧|精) 提神 drink* coffee latte* espresso tea teas wine* beer* cocktail* caffeine "
               "beverage* energy_level* energy_drink*", "diet!"),
    "alcohol": ("", "喝酒 ~[白黄红啤米清]酒 喝两杯 喝一杯 wine* beer* whisky whiskey cocktail* alcohol", "medicine! health! drinks!"),
    "home": ("住在 ~(?<!老)家在 ~搬[到去来]了?(?!\\s*[a-z0-9])(?!大) 住楼上 住店 小区 住处 lives_in live_in based_in neighborhood "
             "neighbourhood resides moved_to",
             "附近 周边 ~去哪(?!吃) 去玩 玩什么 逛 走走 天气 下雨 带伞 气温 降温 散步 外卖 上门 停车场 怎么去 怎么过去 "
             "nearby near_me near_us near_here around_here weather rain* umbrella local things_to_do should_we_do weekend_trip "
             "~how_(?:do|can)_(?:i|we)_get_to", ""),
    "city_life": ("城市 气候 潮湿 干燥 city cities urban suburb* rural climate* humid* crowded densely_populated "
                  "~\\bliving_(?:in|near|far|close)",
                  "定居 落户 搬去 哪个城市 哪座城市 生活成本 relocat* move_to moving_to live_in cities neighborhood* neighbourhood* "
                  "quality_of_life cost_of_living enjoy_living", "home"),
    "hometown": ("老家 长大 出生 故乡 grew_up hometown born_in", "老家 过年 春节 口音 hometown grew_up home_for", "parents!"),
    "housing": ("租的房 租房 房租 租金 房东 装修 搬家 漏水 电线 房子 店面 电梯 两居 landlord lease rent house flat apartment remodel* "
                "wiring damp built_in basement attic renovat*",
                "搬家 租房 房东 装修 漏水 续租 门面 发霉 买房 landlord lease rent renovat* remodel* rewir* drywall mould mold leak* "
                "moving_out basement attic", ""),
    "household": ("冰箱 洗衣机 热水器 空调 暖气 燃气 水电 水管 fridge refrigerator washer dryer dishwasher heater furnace boiler thermostat "
                  "appliance* plumb*",
                  "冰箱 洗衣机 热水器 洗澡水 热水 空调 暖气 漏水 水龙头 水管 马桶 跳闸 停电 停水 燃气 上门修 维修 fridge refrigerator washer "
                  "dryer dishwasher shower hot_water lukewarm heater heating furnace boiler faucet tap toilet plumb* electrician "
                  "thermostat air_conditioning appliance* breaker", ""),
    "internet": ("wifi wi-fi 宽带 光猫 路由器 router", "wifi wi-fi 宽带 路由器 没网 断网 网断 网又断 网速 上不了网 router internet", ""),
    "trash": ("垃圾 trash garbage recycling bins", "垃圾 trash garbage recycling bin bins", ""),
    "keys": ("钥匙 门禁 密码锁 key keys door_code", "钥匙 开锁 门锁 忘带 门禁 key keys lock locked_out ~\\blet\\b.{1,25}\\bin\\b", ""),
    "decor": ("家具 沙发 窗帘 地板 墙 北欧风 原木风 furniture sofa curtain* drapes decor wallpaper glossy matte marble interior* "
              "color_gray home_design in_my_home",
              "家具 沙发 窗帘 地毯 地板 刷墙 刷漆 软装 布置 装修风格 furniture sofa* couch* curtain* blinds rug rugs decor* paint "
              "wall walls floor* tile* cabinet* bedroom living_room dining_room interior* upholster* cushion* lamp* lighting greenery "
              "wallpaper color_palette home_smell* countertop* coffee_table* kitchen_renovation renovat* remodel*", ""),
    "body": ("身高 体重 公斤 减肥 减脂 减到 height weight weighs cm kg lbs",
             "减肥 瘦 体重 体脂 热量 卡路里 增肌 lose_weight weight calorie*", "diet sports"),
    "health": ("受过伤 受伤 腰 膝 颈椎 腱鞘炎 手腕 胃 血压 血糖 糖尿病 哮喘 头疼 头痛 偏头痛 心慌 怀孕 手术 失眠 惧高 恐高 近视 老花 听力 "
               "耳朵背 慢性 体检 病 过敏 asthma injur* migraine* surgery blood_pressure diabet* insulin pregnan* chronic knee deaf "
               "hearing vision disease replacement fear_of phobia allergic reflux medical_condition sensitive_skin condition "
               "~(?:motion|altitude|sea)_sick\\w*",
               "疼 痛 酸 受伤 身体 医生 医院 看病 看医生 体检 头晕 恶心 肚子 过敏 焦虑 压力 牙 眼睛 膝盖 痒 发炎 肿 扭 崴 蜇 恢复 运动 锻炼 "
               "健身 跑步 爬山 登山 徒步 pain hurt* ache* aching doctor injur* exercis* workout* health* hike* recover* easier_on eyes "
               "eyesight headache* sick ill dizzy nausea* stomach anxiety anxious stress* mental dentist tooth teeth sore swollen rash "
               "itch* stung sting* wasp bitten symptom* remed* clinic hospital", ""),
    "medicine": ("药 青霉素 头孢 双胍 地平 肾上腺素 medic* pill* penicillin inhaler insulin supplement* vitamin*",
                 "药 感冒 发烧 咳嗽 头孢 阿莫西林 布洛芬 消炎 打针 疫苗 保健品 保健茶 维生素 medicine* medication* antibiotic* amoxicillin "
                 "ibuprofen aspirin pill* prescri* cough supplement* vitamin* remed* ~(?:have|got|with)_a_(?:cold|fever|flu)", "health allergies!"),
    "sleep": ("睡 作息 熬夜 失眠 夜班 sleep* bedtime insomnia bedroom night_shift*",
              "睡 失眠 熬夜 早起 犯困 补觉 午休 sleep* insomnia tired bedtime nap naps ~晚上.{0,14}点", "drinks"),
    "beauty": ("护肤 化妆 敏感肌 皮肤 香水 头发 skin skincare beauty makeup cosmetic* fragrance* perfume scent* hair personal_care",
               "护肤 化妆 面霜 精华 防晒 洗面奶 面膜 口红 粉底 眼影 香水 洗发 沐浴露 头发 发型 痘 skin skincare makeup cosmetic* beauty "
               "cream creams serum* lotion* moistur* sunscreen scrub* cleanser* shampoo* conditioner* hair* perfume* fragrance* "
               "lipstick* foundation primer* eyeshadow* mascara nail nails acne deodorant soap* spa", "allergies!"),
    "clothes": ("穿 尺码 码半 鞋 衣服 皮革 裤 裙 wear wears wearing size shoe* clothes clothing leather skirt* dress dresses tops",
                "穿 衣服 裤 裙 鞋 外套 大衣 毛衣 西装 羽绒服 帽子 围巾 尺码 搭配 wear outfit* shoe* boot boots sneaker* sandals heels dress "
                "dresses jacket* coat* jeans pants suit size shirt* top tops sweater* clothes clothing wardrobe fashion* trendy stylish",
                ""),
    "shopping": ("买东西 牌子 品牌 二手 极简 开发票 保健品 会员卡 buys brand* second-hand secondhand used_gear minimalist membership "
                 "fair_trade organic",
                 "买 选哪个 牌子 品牌 哪款 性价比 送 礼物 推销 buy buying gift* present* which_one worth_it order product products brand*", ""),
    "travel": ("旅行 旅游 出差 酒店 民宿 靠窗 过道 座位 飞机 高铁 火车 机票 护照 签证 去玩 看海 出远门 trip trips travel* hotel* resort* "
               "flight* flying aisle window_seat* seat seats train trains passport visa vacation* visit visiting railcard beachfront "
               "theme_park* sightseeing destination* ~(?:打算|想|计划|准备|怕).{0,14}(?:去|玩|坐)",
               "出差 旅行 旅游 机票 酒店 民宿 订票 行程 几天 攻略 自驾 度假 出国 航班 转机 高铁 火车票 行李 海边 怎么玩 怎么走 "
               "~去.{2,8}(?:要带|带什么|带些什么|带的|玩|待几天) trip trips travel* flight* fly flying airline* airport* hotel* hostel* airbnb "
               "resort* itinerary vacation* cruise* beach* pack_for packing visit visiting place_to_stay places_to_stay "
               "accommodation* tour tours destination* abroad attraction* "
               "~where_(?:we're|we_are|i'm|i_am)_(?:going|travell?ing|flying|headed|staying) " + _PLACE, "home activities!"),
    "activities": ("怕水 怕高 恐高 惧高 怕热 怕冷 人多 heights phobia water_activit* outdoor* nature crowd* adventur* activit* theme_park* "
                   "cold_weather extreme_heat excessive_heat aerial stand-up comedy_show* retreat* desert* sport sports "
                   "motorsport* gambl* betting haunted event events entertainment",
                   _THINGS_TO_DO, "travel!"),
    "papers": ("护照 签证 驾照 执照 身份证 证件 到期 passport visa license licence expire* permit railcard",
               "护照 签证 驾照 执照 出国 证件 到期 过期 passport visa abroad license licence expire* renew*", ""),
    "vehicle": ("~开.{0,8}车 车位 驾照 电动车 货车 轿车 摩托 机车 汽车 车牌 车险 car cars drive drives driving bike bikes motorcycle scooter "
                "suv suvs vehicle* minivan* convertible* truck* timing_belt mileage diesel hybrid* transmission*",
                "停车 车停 我的车 我车 开车 买车 换车 新车 修车 洗车 加油 充电桩 自驾 怎么去 car cars drive drives driving parking bike "
                "road_trip* tire* tyre* vehicle* suv* minivan* truck* sedan* hatchback* gas_mileage fuel* mechanic oil_change ~how_(?:do|can)_(?:i|we)_get_to", ""),
    "commute": ("地铁 通勤 公交 上班.{0,4}骑 commute* subway",
                "通勤 上班路上 路上 地铁 公交 commut* subway get_to_work", ""),
    "pets": ("猫 狗 宠物 鱼缸 乌龟 仓鼠 兔子 鹦鹉 英短 ~养了.{0,4}(?:只|条|缸) cat cats dog dogs pet pets puppy kitten fish tortoise turtle "
             "hamster rabbit parrot collie beagle bird birds reptile* snake*",
             "猫 狗 宠物 鱼缸 乌龟 仓鼠 兔子 驱虫 兽医 猫粮 狗粮 猫砂 遛狗 cat cats dog dogs pet pets puppy kitten vet tortoise turtle "
             "aquarium adopt*", "allergies!"),
    "plants": ("种了 种菜 阳台 花园 盆栽 君子兰 ~养了.{0,3}盆 garden* plant plants grows flowers",
               "种 浇水 浇花 施肥 盆栽 植物 绿植 养花 叶子 garden* plant plants planting seed* soil greenery houseplant* lawn", "home!"),
    "money": ("预算 存钱 存了 攒 基金 股票 定投 理财 工资 退休金 收入 房贷 月供 贷款 首付 ~欠(?!.{0,5}人情) saving budget invest* "
              "mortgage loan* salary income debt* funds repayment",
              "~(?<!多少)钱(?!要[付交]) 预算 存款 理财 投资 基金 股票 贷款 房贷 买房 工资 首付 够不够花 省钱 afford budget invest* save "
              "saving savings money cost costs refinanc* loan* mortgage debt* salary retire*", ""),
    "bills": ("账单 话费 缴费 还款 房租 社保 保险 套餐 到期 抄表 抄一次表 ~欠(?!.{0,5}人情) bill bills rent insurance contract renew* tax taxes",
              "账单 话费 缴费 要交 要付 还款 房租 续费 卡费 抄表 表什么时候抄 bill bills owe renew* tax taxes insurance due", ""),
    "movies": ("电影 片 追剧 看剧 看电视 电视剧 综艺 动漫 纪录片 历史剧 科幻 悬疑 恐怖 爱情片 genre* sci-fi science_fiction fantasy horror "
               "romantic romance period_piece* period_drama* paranormal supernatural movie* film* show shows series tv anime animation documentar* drama* "
               "comed* musical* theater theatre plays",
               "电影 看什么 电视剧 追剧 综艺 动漫 纪录片 什么剧 剧好 剧看 movie* film* watch watching series tv anime animat* drama* "
               "netflix cinema comed* documentar* theater theatre theatrical musical* broadway show shows entertainment", ""),
    "music": ("歌 音乐 听 乐队 钢琴 吉他 二胡 相声 评弹 京剧 播客 song* music band bands jazz piano guitar violin podcast* vinyl",
              "歌 音乐 听什么 听点 听听 播客 歌单 演唱会 戏曲 京剧 段戏 song* music* playlist* podcast* listen* concert* band bands "
              "album* festival*", ""),
    "publishing": ("博客 部落格 公众号 小红书 抖音 视频号 短视频 频道 粉丝 订阅者 blog* newsletter* channel youtube podcast_about substack "
                   "followers subscribers",
                   "博客 部落格 公众号 小红书 抖音 视频号 短视频 频道 涨粉 选题 blog* newsletter* youtube substack followers subscribers", ""),
    "books": ("看书 读书 小说 阅读 科幻 悬疑 genre* sci-fi science_fiction fantasy stories dystopian superhero* fiction novel* books reads reading author* library comic* graphic_novel* biograph* textbook*",
              "书 小说 阅读 漫画 读什么 book books novel* read reading comic* audiobook* kindle memoir*", ""),
    "games": ("游戏 游戏机 game games gaming esports rpgs", "游戏 桌游 手游 game games gaming rpg* role_playing ps4 ps5 xbox console*", ""),
    "sports": ("跑步 瑜伽 健身 游泳 爬山 登山 徒步 骑行 打球 篮球 足球 羽毛球 太极 走.{0,6}步 runs ~\\brunning\\b(?!_(?:windows|linux|fedora|ubuntu|macos|android|ios|a|an|the|out|late|on)\\b) yoga gym swim* hik* cycl* "
               "basketball soccer tennis climb* marathon jog* 10k race fitness exercise* exercising workout* sport sports training_for",
               "运动 锻炼 健身 跑步 瑜伽 游泳 爬山 登山 徒步 骑行 路线 配速 拉伸 exercis* workout* run runs running hike hikes hiking swim* "
               "yoga pilates gym pace trail* marathon triathlon training cardio stretch* fitness fit active physical_activit* "
               "sport sports ski skiing dance dancing", "health!"),
    "making": ("画画 国画 手工 摄影 相机 编织 木工 镜头 照片 procreate photoshop lightroom illustrator figma draw* paint* knit* craft* photo* "
               "camera* illustrat* woodwork* canoe",
               "画 拍照 照片 相机 镜头 手工 编织 draw* paint* camera* lens* photo* craft* knit* yarn brush*", ""),
    "devices": ("手机 电脑 笔记本 平板 屏幕 显示器 安卓 华为 智能家居 隐私 electronic* gadget* technology tech smart_home voice_recognition "
                "voice_assistant* privacy iphone ipad android mac macbook thinkpad windows laptop phone tablet monitor "
                "wearable* smartwatch*",
                "我的手机 我的电脑 换手机 换电脑 电脑里 平板 屏幕 显示器 耳机 my_phone my_laptop my_computer laptop tablet monitor "
                "my_screen my_ipad gadget* smart_home security_system* tracker* track_my ~\\btrack_.{0,20}(?:progress|metrics|health)", ""),
    "coding": ("编程 代码 前端 后端 typescript python java golang rust programming codes prefers_go written_in",
               "代码 函数 报错 接口 脚本 重构 code function script error* helper api implement* refactor* bug bugs", ""),
    "study": ("考试 高考 考研 在读 读研 高三 学习 年级 专业 成绩 备考 上课 补习 exam* studies studying student school college degree course* "
              "learn* textbook* education* lecture* classroom* flashcard* self-paced classes tutorial* instruction",
              "考试 复习 备考 学习 自学 怎么学 志愿 报考 学校 专业 补习 成绩 考研 高考 教程 课程 网课 古诗 作业 论文 exam* study studying "
              "revise revision school* learn learning understand course* tutorial* homework educational", ""),
    "language": ("英语 日语 德语 法语 韩语 西班牙语 口语 外语 六级 雅思 english spanish german french portuguese japanese korean igbo "
                 "fluent speaks",
                 "英语 日语 德语 德文 法语 韩语 英文怎么 口语 外语 单词 language* vocabulary pronounc* how_do_i_say", ""),
    "self": ("岁 年生 ~(?<![直下家])属(?!于) 血型 years_old age blood_type ~is_\\d+",
             "我多大 我几岁 我属 虚岁 周岁 ~我.{0,4}(?:多大|几岁)(?!的) 自我介绍 how_old_am_i bio introduce_myself", ""),
    "parents": ("", "", ""),
    "family": ("", "全家 家人 一家人 家里人 family", ""),
}
