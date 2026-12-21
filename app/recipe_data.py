"""
小冰家 - 本地菜谱初始数据

第一批菜谱共 3 道，默认按 2 人份设计。
食材 required=True 表示参与库存匹配的主要食材；
required=False 表示调味料等可选食材。
"""

RECIPES = [
    {
        "name": "西红柿炒鸡蛋",
        "image_url": (
            "https://www.chowhound.com/img/gallery/"
            "19-scrambled-egg-dishes-around-the-world/"
            "chinese-tomato-egg-1774061547.jpg"
        ),
        "description": "经典家常菜，西红柿酸甜多汁，鸡蛋鲜嫩蓬松，做法简单，适合日常家庭用餐。",
        "difficulty": "简单",
        "cooking_time": 15,
        "ingredients": [
            {
                "name": "西红柿",
                "quantity": 2,
                "unit": "个",
                "required": True
            },
            {
                "name": "鸡蛋",
                "quantity": 3,
                "unit": "个",
                "required": True
            },
            {
                "name": "食用油",
                "quantity": "适量",
                "unit": "",
                "required": False
            },
            {
                "name": "盐",
                "quantity": "适量",
                "unit": "",
                "required": False
            },
            {
                "name": "白糖",
                "quantity": "少许",
                "unit": "",
                "required": False
            }
        ],
        "steps": [
            "将西红柿洗净，切成大小适中的块。",
            "将鸡蛋打入碗中，加入少许盐，搅拌均匀。",
            "锅中倒入适量食用油，烧热后倒入鸡蛋液。",
            "待鸡蛋凝固后翻炒成块，盛出备用。",
            "锅中加入少许食用油，放入西红柿翻炒。",
            "炒至西红柿出汁后，加入炒好的鸡蛋。",
            "根据个人口味加入盐和少许白糖，翻炒均匀即可出锅。"
        ]
    },

    {
        "name": "蒜蓉炒青菜",
        "image_url": (
            "https://storage.googleapis.com/open-merchant-app-assets/"
            "danmodern/items/12a4392e-2695-40a5-aee8-6b10e21921eb.jpg"
        ),
        "description": "清爽可口的家常蔬菜，搭配蒜末快速翻炒，保留青菜鲜嫩口感。",
        "difficulty": "简单",
        "cooking_time": 10,
        "ingredients": [
            {
                "name": "青菜",
                "quantity": 300,
                "unit": "克",
                "required": True
            },
            {
                "name": "大蒜",
                "quantity": 4,
                "unit": "瓣",
                "required": True
            },
            {
                "name": "食用油",
                "quantity": "适量",
                "unit": "",
                "required": False
            },
            {
                "name": "盐",
                "quantity": "适量",
                "unit": "",
                "required": False
            }
        ],
        "steps": [
            "将青菜摘洗干净，沥干水分。",
            "将大蒜去皮，切成蒜末。",
            "锅中倒入适量食用油，烧热后放入蒜末炒出香味。",
            "倒入青菜，大火快速翻炒。",
            "待青菜变软后加入适量盐。",
            "继续翻炒均匀，青菜熟透后即可出锅。"
        ]
    },

    {
        "name": "土豆炖鸡",
        "image_url": (
            "https://fotile-iotcloud-test.oss-cn-hangzhou.aliyuncs.com/"
            "avatars/1c5879a9-e874-4ca0-b1ff-9b20f7cc971b.jpg"
        ),
        "description": "鸡肉鲜香入味，土豆软糯绵密，汤汁浓郁，是一道适合家庭分享的家常炖菜。",
        "difficulty": "中等",
        "cooking_time": 40,
        "ingredients": [
            {
                "name": "鸡肉",
                "quantity": 300,
                "unit": "克",
                "required": True
            },
            {
                "name": "土豆",
                "quantity": 2,
                "unit": "个",
                "required": True
            },
            {
                "name": "生姜",
                "quantity": 3,
                "unit": "片",
                "required": True
            },
            {
                "name": "大蒜",
                "quantity": 2,
                "unit": "瓣",
                "required": True
            },
            {
                "name": "生抽",
                "quantity": 2,
                "unit": "勺",
                "required": False
            },
            {
                "name": "食用油",
                "quantity": "适量",
                "unit": "",
                "required": False
            },
            {
                "name": "盐",
                "quantity": "适量",
                "unit": "",
                "required": False
            }
        ],
        "steps": [
            "将鸡肉洗净，切成适当大小的块。",
            "将土豆去皮，洗净后切成滚刀块。",
            "将生姜切片，大蒜去皮备用。",
            "锅中加入适量食用油，放入姜片和大蒜炒出香味。",
            "放入鸡肉翻炒至表面变色。",
            "加入生抽，翻炒均匀。",
            "加入适量清水，大火烧开后转中小火炖煮。",
            "鸡肉炖至基本熟透后加入土豆块。",
            "继续炖煮至土豆软烂、鸡肉熟透。",
            "根据口味加入适量盐，搅拌均匀即可出锅。"
        ]
    }
]
