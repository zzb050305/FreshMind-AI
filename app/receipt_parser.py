import re
from decimal import Decimal, InvalidOperation


IGNORE_WORDS = {
    "品名", "商品", "名称", "数量", "单价", "小计",
    "合计", "总计", "应付", "实付", "找零",
    "优惠", "折扣", "金额", "税额", "收银员",
    "收银", "会员", "付款", "支付", "微信支付",
    "支付宝", "现金", "银行卡", "谢谢惠顾",
    "欢迎光临", "交易成功", "打印时间",
}


CATEGORY_KEYWORDS = {
    "蔬菜水果": [
        "青菜", "白菜", "小白菜", "上海青", "油麦菜",
        "生菜", "菠菜", "芹菜", "西芹", "香菜",
        "韭菜", "菜心", "空心菜", "牛心菜", "包菜",
        "卷心菜", "甘蓝", "莴笋", "莴苣", "西兰花",
        "花菜", "菜花", "黄瓜", "冬瓜", "南瓜",
        "苦瓜", "丝瓜", "茄子", "西红柿", "番茄",
        "土豆", "马铃薯", "红薯", "山药", "萝卜",
        "胡萝卜", "白萝卜", "青萝卜", "洋葱",
        "大葱", "小葱", "葱", "姜", "蒜",
        "辣椒", "青椒", "牛椒", "圆椒", "甜椒",
        "彩椒", "豆角", "四季豆", "豇豆",
        "豌豆", "毛豆", "豆芽", "蘑菇",
        "香菇", "金针菇", "平菇", "木耳",
        "笋", "竹笋", "茭白", "莲藕",
        "苹果", "香蕉", "橙子", "橘子", "柚子",
        "葡萄", "草莓", "蓝莓", "樱桃", "车厘子",
        "西瓜", "哈密瓜", "甜瓜", "芒果", "菠萝",
        "凤梨", "猕猴桃", "奇异果", "梨", "桃子",
        "油桃", "李子", "荔枝", "龙眼", "柠檬",
        "火龙果", "榴莲", "山竹", "石榴",
    ],
    "肉禽蛋类": [
        "猪肉", "牛肉", "羊肉", "鸡肉", "鸭肉",
        "鹅肉", "排骨", "五花肉", "里脊",
        "鸡翅", "鸡腿", "牛腩", "肉馅",
        "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋",
    ],
    "水产海鲜": [
        "鱼", "虾", "蟹", "贝", "鱿鱼",
        "墨鱼", "带鱼", "鲈鱼", "鲫鱼",
        "三文鱼", "蛤蜊", "扇贝",
    ],
    "乳制品": [
        "牛奶", "酸奶", "奶酪", "芝士",
    ],
    "主食粮油": [
        "大米", "白米", "面粉", "面条",
        "挂面", "食用油", "花生油", "菜籽油",
        "玉米油", "橄榄油", "杂粮",
    ],
}


UNIT_PATTERN = (
    r"千克|公斤|kg|g|克|斤|两|"
    r"个|根|颗|只|袋|盒|瓶|包|罐"
)

QUANTITY_PATTERN = re.compile(
    rf"(\d+(?:\.\s*|,\s*)?\d*)\s*({UNIT_PATTERN})",
    re.IGNORECASE
)

ITEM_NUMBER_PATTERN = re.compile(
    r"^\s*\d+\s*[.、．,，:：\-]?\s*"
)

PRICE_ONLY_PATTERN = re.compile(
    r"^[\s\d.,，￥¥元/\-]+$"
)


def normalize_unit(unit):
    unit = unit.strip().lower()

    mapping = {
        "kg": "千克",
        "千克": "千克",
        "公斤": "千克",
        "g": "克",
        "克": "克",
        "斤": "斤",
        "两": "两",
        "个": "个",
        "根": "根",
        "颗": "颗",
        "只": "只",
        "袋": "袋",
        "盒": "盒",
        "瓶": "瓶",
        "包": "包",
        "罐": "罐",
    }

    return mapping.get(unit, unit)


def normalize_quantity(value):
    value = re.sub(r"\s+", "", value)
    value = value.replace(",", ".")

    try:
        number = Decimal(value)

        if not number.is_finite() or number <= 0:
            return None

        return format(number.normalize(), "f")

    except (InvalidOperation, ValueError):
        return None


def clean_product_name(text):
    if not text:
        return ""

    text = text.strip()

    text = ITEM_NUMBER_PATTERN.sub("", text)

    text = QUANTITY_PATTERN.sub("", text)

    # 去除价格及金额
    text = re.sub(
        r"\s+\d+[.,]\d{2}\s*.*$",
        "",
        text
    )

    text = text.strip(" \t\r\n:：;；,，.。|丨-—_")
    text = re.sub(r"\s+", "", text)

    if not text:
        return ""

    if text in IGNORE_WORDS:
        return ""

    if PRICE_ONLY_PATTERN.fullmatch(text):
        return ""

    if re.fullmatch(
        rf"[\d.,]+(?:{UNIT_PATTERN})?",
        text,
        re.IGNORECASE
    ):
        return ""

    return text


def guess_category(name):
    for category, keywords in CATEGORY_KEYWORDS.items():
        for keyword in keywords:
            if keyword in name:
                return category

    return "其他"


def extract_quantity(line):
    if not line:
        return None

    # 修复 OCR 常见错误：
    # 0. 676kg -> 0.676kg
    line = re.sub(
        r"(\d+)\.\s+(\d+)",
        r"\1.\2",
        line
    )

    match = QUANTITY_PATTERN.search(line)

    if not match:
        return None

    quantity = normalize_quantity(match.group(1))

    if quantity is None:
        return None

    return {
        "quantity": quantity,
        "unit": normalize_unit(match.group(2))
    }


def parse_receipt_ocr_lines(ocr_text):
    if not ocr_text:
        return []

    lines = ocr_text.replace("\r", "\n").split("\n")

    items = []
    pending_name = ""

    for raw_line in lines:
        line = raw_line.strip()

        if not line:
            continue

        # 忽略小票表头和说明文字
        if not ITEM_NUMBER_PATTERN.match(line):
            if any(word in line for word in IGNORE_WORDS):
                continue

        # 先识别数量
        quantity_info = extract_quantity(line)

        if quantity_info:
            name_part = QUANTITY_PATTERN.sub("", line)

            name_part = re.sub(
                r"\s+\d+[.,]\d{2}\s*.*$",
                "",
                name_part
            )

            name = clean_product_name(name_part)

            if not name:
                name = pending_name

            pending_name = ""

            if not name:
                continue

            items.append({
                "name": name,
                "quantity": quantity_info["quantity"],
                "unit": quantity_info["unit"],
                "category": guess_category(name)
            })

            continue

        # 当前行没有数量，暂存商品名称
        name = clean_product_name(line)

        if name:
            pending_name = name

    return items


def parse_receipt_ocr_text(ocr_text):
    return parse_receipt_ocr_lines(ocr_text)