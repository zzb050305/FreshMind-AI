import json
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import current_user, login_required
from PIL import Image, ImageEnhance, ImageOps
import pytesseract

from app.receipt_parser import parse_receipt_ocr_text

from app import db
from app.models import (
    Family,
    FamilyMember,
    Ingredient,
    ConsumptionRecord,
    Recipe
)


main = Blueprint("main", __name__)

# 统一使用四位小数
QUANTITY_DECIMAL_PLACES = Decimal("0.0001")
MAX_QUANTITY = Decimal("1000000")

# 库存不足提醒标准
LOW_STOCK_THRESHOLD = Decimal("1")

# 全系统统一允许的食材单位
ALLOWED_INGREDIENT_UNITS = [
    "克", "千克", "斤",
    "个", "根", "颗", "只",
    "袋", "盒", "瓶", "包", "罐"
]


def normalize_quantity(value):
    """将数量转换为最多四位小数的 Decimal。"""
    quantity = Decimal(str(value)).quantize(
        QUANTITY_DECIMAL_PLACES,
        rounding=ROUND_HALF_UP
    )

    if not quantity.is_finite():
        raise ValueError("数量必须是有效数字")

    return quantity


def parse_quantity(value):
    """解析并验证数量。"""
    quantity = Decimal(str(value).strip())

    if not quantity.is_finite():
        raise ValueError("数量必须是有效数字")

    quantity = normalize_quantity(quantity)

    if quantity <= 0 or quantity > MAX_QUANTITY:
        raise ValueError("数量超出有效范围")

    return quantity


def format_quantity(value):
    quantity = normalize_quantity(value)
    formatted = format(quantity, "f")

    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")

    return formatted


def get_user_membership():
    """获取当前用户的家庭成员关系"""
    return FamilyMember.query.filter_by(
        user_id=current_user.id
    ).first()


def get_user_family():
    """获取当前用户所属家庭"""
    membership = get_user_membership()
    return membership.family if membership else None


def get_ingredient_categories():
    return [
        "蔬菜水果", "肉禽蛋类", "水产海鲜", "乳制品",
        "主食粮油", "饮料零食", "调味品", "其他"
    ]


def get_storage_locations():
    return ["冷藏室", "冷冻室", "常温区"]


def get_family_ingredient(ingredient_id, family):
    """只获取当前家庭的食材"""
    if not family:
        return None

    return Ingredient.query.filter_by(
        id=ingredient_id,
        family_id=family.id
    ).first()


# =========================================================
# 菜谱推荐辅助函数
# =========================================================

def load_recipe_data(recipe):
    """读取菜谱中的 JSON 食材和制作步骤。"""
    try:
        ingredients = json.loads(recipe.ingredients_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        ingredients = []

    try:
        steps = json.loads(recipe.steps_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        steps = []

    if not isinstance(ingredients, list):
        ingredients = []

    if not isinstance(steps, list):
        steps = []

    return ingredients, steps


def get_recipe_ingredient_status(recipe_ingredients, family_ingredients):
    """
    根据当前家庭库存匹配菜谱食材。

    规则：
    1. 食材名称必须一致。
    2. 数量和单位必须匹配。
    3. 主要食材不足时不能判定为充足。
    4. required=False 的调味料不影响主要食材匹配。
    5. 记录临期食材，供推荐排序使用。
    """

    today = date.today()
    three_days_later = today + timedelta(days=3)

    statuses = []
    missing_count = 0
    matched_count = 0
    expiring_count = 0

    for recipe_item in recipe_ingredients:
        name = str(recipe_item.get("name", "")).strip()
        unit = str(recipe_item.get("unit", "")).strip()
        required = recipe_item.get("required", True)
        required = required is not False

        quantity_text = recipe_item.get("quantity")

        try:
            required_quantity = Decimal(str(quantity_text))
            numeric_quantity = required_quantity.is_finite()
        except (InvalidOperation, ValueError, TypeError):
            numeric_quantity = False
            required_quantity = Decimal("0")

        # 适量、少许等文字用量不参与数量比较
        if not numeric_quantity:
            statuses.append({
                "name": name,
                "quantity": quantity_text,
                "unit": unit,
                "required": required,
                "available_quantity": None,
                "status": "optional",
                "status_text": "按需准备",
                "sufficient": None
            })
            continue

        matched_ingredients = [
            item for item in family_ingredients
            if item.name.strip() == name
            and item.unit.strip() == unit
        ]

        available_quantity = sum(
            (
                normalize_quantity(item.quantity)
                for item in matched_ingredients
            ),
            Decimal("0")
        )

        sufficient = available_quantity >= required_quantity

        has_expiring_stock = any(
            item.expiry_date
            and today <= item.expiry_date <= three_days_later
            and normalize_quantity(item.quantity) > 0
            for item in matched_ingredients
        )

        if sufficient:
            matched_count += 1

            if has_expiring_stock:
                expiring_count += 1

            status = "sufficient"
            status_text = "库存充足"

        else:
            if required:
                missing_count += 1

            status = "insufficient" if available_quantity > 0 else "missing"
            status_text = (
                "库存不足" if available_quantity > 0 else "需要购买"
            )

        statuses.append({
            "name": name,
            "quantity": quantity_text,
            "unit": unit,
            "required": required,
            "available_quantity": available_quantity,
            "status": status,
            "status_text": status_text,
            "sufficient": sufficient,
            "has_expiring_stock": has_expiring_stock
        })

    return {
        "ingredients": statuses,
        "missing_count": missing_count,
        "matched_count": matched_count,
        "expiring_count": expiring_count,
        "total_required": sum(
            1 for item in recipe_ingredients
            if item.get("required", True) is not False
            and isinstance(item.get("quantity"), (int, float))
        )
    }


# =========================================================
# AI 智能管家本地问答辅助函数
# =========================================================

def build_ai_chat_response(message, family):
    """
    使用关键词识别和规则判断生成回答。
    不调用外部 AI API，只读取当前家庭的数据。
    """

    question = message.strip()
    normalized_question = question.lower()

    today = date.today()
    three_days_later = today + timedelta(days=3)

    # 只查询当前家庭的食材
    family_ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).all()

    # 天气问题
    weather_keywords = [
        "天气", "气温", "下雨", "晴天", "阴天",
        "温度", "天气预报", "会不会下雨"
    ]

    if any(keyword in question for keyword in weather_keywords):
        return (
            "我目前还没有接入天气数据服务，暂时无法准确查询实时天气。"
            "为了避免提供不准确的信息，建议你查看手机天气应用。"
        )

    # 已过期食材
    expired_keywords = [
        "已经过期", "已过期", "过期的", "过期食材",
        "哪些过期", "有没有过期", "过期了吗"
    ]

    if any(keyword in question for keyword in expired_keywords):
        expired = [
            item for item in family_ingredients
            if item.expiry_date
            and item.expiry_date < today
        ]

        if not expired:
            return "目前没有发现已经过期的食材。"

        lines = ["以下食材已经超过保质期："]

        for item in sorted(expired, key=lambda x: x.expiry_date):
            lines.append(
                f"• {item.name}：{format_quantity(item.quantity)}"
                f"{item.unit}，到期日期：{item.expiry_date.isoformat()}"
            )

        lines.append("建议及时检查这些食材，确认是否还能安全食用。")

        return "\n".join(lines)

    # 即将过期食材
    expiring_keywords = [
        "快过期", "即将过期", "临期", "快到期",
        "哪些要过期", "保质期", "近期过期"
    ]

    if any(keyword in question for keyword in expiring_keywords):
        expiring = [
            item for item in family_ingredients
            if item.expiry_date
            and today <= item.expiry_date <= three_days_later
        ]

        if not expiring:
            return "目前没有未来3天内到期的食材，可以放心安排其他食材。"

        lines = ["以下食材将在未来3天内到期，建议优先食用："]

        for item in sorted(expiring, key=lambda x: x.expiry_date):
            days_left = (item.expiry_date - today).days

            if days_left == 0:
                time_text = "今天到期"
            else:
                time_text = f"还剩{days_left}天到期"

            lines.append(
                f"• {item.name}：{format_quantity(item.quantity)}"
                f"{item.unit}，{time_text}"
            )

        return "\n".join(lines)

    # 库存不足食材
    low_stock_keywords = [
        "库存不足", "库存不够", "快没了",
        "数量不足", "缺少库存", "库存偏低"
    ]

    if any(keyword in question for keyword in low_stock_keywords):
        low_stock = [
            item for item in family_ingredients
            if normalize_quantity(item.quantity) <= LOW_STOCK_THRESHOLD
        ]

        if not low_stock:
            return "目前没有库存不足的食材，库存情况良好。"

        lines = ["以下食材库存数量小于等于1，建议及时补充："]

        for item in low_stock:
            lines.append(
                f"• {item.name}：{format_quantity(item.quantity)}{item.unit}"
            )

        return "\n".join(lines)

    # 全部食材库存
    inventory_keywords = [
        "有什么食材", "有哪些食材", "冰箱有什么",
        "冰箱里有什么", "当前库存", "全部食材",
        "食材库存", "库存清单", "现在有什么"
    ]

    if any(keyword in question for keyword in inventory_keywords):
        if not family_ingredients:
            return "当前家庭还没有添加食材，可以先去食材管理页面添加。"

        lines = [
            f"当前家庭共有{len(family_ingredients)}种食材："
        ]

        location_order = ["冷藏室", "冷冻室", "常温区"]

        for location in location_order:
            items = [
                item for item in family_ingredients
                if item.storage_location == location
            ]

            if not items:
                continue

            lines.append(f"\n【{location}】")

            for item in items:
                quantity_text = (
                    f"{format_quantity(item.quantity)}{item.unit}"
                )

                expiry_text = (
                    f"，到期日期：{item.expiry_date.isoformat()}"
                    if item.expiry_date else ""
                )

                lines.append(
                    f"• {item.name}：{quantity_text}{expiry_text}"
                )

        return "\n".join(lines)

    # 菜谱推荐
    recipe_keywords = [
        "吃什么", "做什么菜", "推荐菜",
        "推荐菜谱", "有什么菜谱", "可以做什么",
        "今天吃", "做一道菜", "做饭推荐"
    ]

    if any(keyword in question for keyword in recipe_keywords):
        all_recipes = Recipe.query.order_by(
            Recipe.id.asc()
        ).all()

        if not all_recipes:
            return "当前菜谱库中还没有菜谱。"

        recipe_results = []

        for recipe in all_recipes:
            recipe_ingredients, steps = load_recipe_data(recipe)

            match_result = get_recipe_ingredient_status(
                recipe_ingredients,
                family_ingredients
            )

            recipe_results.append({
                "recipe": recipe,
                "missing_count": match_result["missing_count"],
                "matched_count": match_result["matched_count"],
                "expiring_count": match_result["expiring_count"]
            })

        recipe_results.sort(
            key=lambda item: (
                item["missing_count"],
                -item["expiring_count"],
                -item["matched_count"]
            )
        )

        available_recipes = [
            item for item in recipe_results
            if item["missing_count"] == 0
        ]

        if available_recipes:
            lines = ["根据当前家庭库存，推荐以下菜谱："]

            for item in available_recipes[:3]:
                recipe = item["recipe"]

                lines.append(
                    f"• {recipe.name}：主要食材库存充足"
                )

            lines.append("你可以进入「今日菜谱」查看详细食材和制作步骤。")

            return "\n".join(lines)

        if recipe_results:
            lines = [
                "目前没有主要食材全部充足的菜谱，"
                "不过可以考虑以下搭配："
            ]

            for item in recipe_results[:3]:
                recipe = item["recipe"]

                lines.append(
                    f"• {recipe.name}：还缺少"
                    f"{item['missing_count']}种主要食材"
                )

            lines.append("可以进入「今日菜谱」查看具体缺少哪些食材。")

            return "\n".join(lines)

    # 查询指定食材剩余数量
    matched_items = [
        item for item in family_ingredients
        if item.name and item.name in question
    ]

    if matched_items:
        matched_items.sort(
            key=lambda item: len(item.name),
            reverse=True
        )

        ingredient_name = matched_items[0].name

        same_name_items = [
            item for item in family_ingredients
            if item.name == ingredient_name
        ]

        lines = [
            f"当前家庭中「{ingredient_name}」的库存情况："
        ]

        for item in same_name_items:
            lines.append(
                f"• {item.storage_location}："
                f"{format_quantity(item.quantity)}{item.unit}"
            )
        units = set(item.unit for item in same_name_items)

        if len(units) > 1:
            lines.append(
                "注意：该食材存在不同库存单位，"
                "目前无法准确合并换算，请分别查看。"
            )

        return "\n".join(lines)

    return (
        "我暂时还不能理解这个问题。你可以试着问我：\n"
        "• 冰箱里现在有什么食材？\n"
        "• 哪些食材快过期了？\n"
        "• 有哪些食材已经过期？\n"
        "• 哪些食材库存不足？\n"
        "• 西红柿还剩多少？\n"
        "• 今天适合做什么菜？"
    )


# =========================================================
# 本地小票 OCR 识别辅助函数
# =========================================================

RECEIPT_MAX_IMAGE_SIZE = 8 * 1024 * 1024


def recognize_receipt_image(image_bytes):
    """
    使用固定列坐标和纵向位置匹配小票商品。

    小票版式固定：
    1. 商品名称列：图片宽度约 2.4%～29%。
    2. 单价列：约 29%～47.6%，不参与数量识别。
    3. 数量列：约 47.6%～72.4%。
    4. 金额列：约 72.4%～94%，不参与数量识别。

    商品名称与数量按识别框的纵坐标匹配，不按列表顺序强行配对。
    识别结果仅作为人工核对候选，不会直接写入库存。
    """

    def collect_text_rows(image_region, lang):
        """通过 OCR 文字框的纵坐标，将同一行的文字合并。"""
        data = pytesseract.image_to_data(
            image_region,
            lang=lang,
            config="--oem 3 --psm 6",
            output_type=pytesseract.Output.DICT
        )

        words = []
        heights = []

        for index, raw_text in enumerate(data.get("text", [])):
            text = str(raw_text).strip()

            if not text:
                continue

            try:
                confidence = float(data["conf"][index])
            except (KeyError, TypeError, ValueError):
                confidence = -1

            # Tesseract 的 -1 通常代表非文字层级；低置信度文字仍保留，
            # 后续还会通过名称规则、数量格式和行位置进行筛选。
            if confidence < 0:
                continue

            left = int(data["left"][index])
            top = int(data["top"][index])
            word_height = max(1, int(data["height"][index]))
            center_y = top + word_height / 2

            words.append({
                "text": text,
                "left": left,
                "center_y": center_y,
                "height": word_height
            })
            heights.append(word_height)

        if not words:
            return [], heights

        typical_height = sorted(heights)[len(heights) // 2]
        same_row_tolerance = max(6, typical_height * 0.65)

        words.sort(key=lambda item: (item["center_y"], item["left"]))

        grouped_rows = []

        for word in words:
            if (
                not grouped_rows
                or abs(
                    word["center_y"] - grouped_rows[-1]["center_y"]
                ) > same_row_tolerance
            ):
                grouped_rows.append({
                    "center_y": word["center_y"],
                    "words": [word]
                })
            else:
                row = grouped_rows[-1]
                row["words"].append(word)
                row["center_y"] = sum(
                    item["center_y"] for item in row["words"]
                ) / len(row["words"])

        rows = []

        for row in grouped_rows:
            row["words"].sort(key=lambda item: item["left"])
            rows.append({
                "text": " ".join(
                    item["text"] for item in row["words"]
                ).strip(),
                "center_y": row["center_y"]
            })

        return rows, heights

    with Image.open(io.BytesIO(image_bytes)) as source_image:
        image = ImageOps.exif_transpose(source_image)
        image.load()

        if image.width * image.height > 25_000_000:
            raise ValueError("图片尺寸过大，请压缩后重新上传。")

        image = image.convert("L")
        image = ImageOps.autocontrast(image)
        image = ImageEnhance.Contrast(image).enhance(1.8)

        # 放大图片，提高中文笔画和重量数字的识别效果。
        if image.width < 1800:
            scale = 1800 / image.width
            new_height = int(image.height * scale)
            image = image.resize(
                (1800, new_height),
                Image.Resampling.LANCZOS
            )

        width, height = image.size

        # 整图 OCR 仅用于向用户展示原始识别文本。
        full_text = pytesseract.image_to_string(
            image,
            lang="chi_sim+eng",
            config="--oem 3 --psm 6"
        )

        # 按用户确认的固定小票版式截取列，排除单价列和金额列。
        name_region = image.crop((
            int(width * 0.024),
            0,
            int(width * 0.29),
            height
        ))

        quantity_region = image.crop((
            int(width * 0.476),
            0,
            int(width * 0.724),
            height
        ))

        name_text = pytesseract.image_to_string(
            name_region,
            lang="chi_sim",
            config="--oem 3 --psm 6"
        )

        quantity_text = pytesseract.image_to_string(
            quantity_region,
            lang="chi_sim+eng",
            config="--oem 3 --psm 6"
        )

        name_rows, name_heights = collect_text_rows(
            name_region,
            "chi_sim"
        )

        quantity_rows, quantity_heights = collect_text_rows(
            quantity_region,
            "chi_sim+eng"
        )

    # -----------------------------------------------------
    # 提取商品名称及其纵坐标
    # -----------------------------------------------------

    name_candidates = []

    for row in name_rows:
        line = row["text"].strip()

        if not line:
            continue

        # 去除商品序号。
        line = re.sub(
            r"^\s*\d+\s*[.、．,，:：\-]?\s*",
            "",
            line
        )

        if not line:
            continue

        # 名称列中出现数字时不作为可靠商品名称。
        if re.search(r"\d", line):
            continue

        if re.search(
            r"(?:kg|千克|公斤|克|斤|两)",
            line,
            re.IGNORECASE
        ):
            continue

        # 过滤表头、金额说明及非商品信息。
        if any(
            keyword in line
            for keyword in (
                "品名", "商品", "名称", "数量", "单价", "小计",
                "合计", "总计", "应付", "实付", "找零"
            )
        ):
            continue

        line = re.sub(
            r"[^\u4e00-\u9fffA-Za-z]",
            "",
            line
        )

        if line:
            name_candidates.append({
                "name": line,
                "center_y": row["center_y"]
            })

    # -----------------------------------------------------
    # 提取数量及其纵坐标
    # -----------------------------------------------------

    quantity_pattern = re.compile(
        r"(?<!\d)(\d+(?:[.,]\s*\d+)?)\s*"
        r"(kg|千克|公斤|g|克|斤|两)(?![\u4e00-\u9fff])",
        re.IGNORECASE
    )

    quantity_candidates = []

    for row in quantity_rows:
        line = row["text"].strip()

        if not line:
            continue

        matches = list(quantity_pattern.finditer(line))

        # 一行出现多个重量时无法确定对应关系，宁可跳过。
        if len(matches) != 1:
            continue

        match = matches[0]
        number = re.sub(
            r"\s+",
            "",
            match.group(1)
        ).replace(",", ".")

        try:
            quantity = Decimal(number)

            if not quantity.is_finite() or quantity <= 0:
                continue

        except (InvalidOperation, ValueError):
            continue

        unit = match.group(2).lower()

        if unit in ("kg", "千克", "公斤"):
            unit = "千克"
        elif unit in ("g", "克"):
            unit = "克"

        quantity_candidates.append({
            "quantity": format(quantity.normalize(), "f"),
            "unit": unit,
            "center_y": row["center_y"]
        })

    # -----------------------------------------------------
    # 根据纵坐标匹配名称与数量，不使用 zip 顺序配对
    # -----------------------------------------------------

    candidates = []

    all_heights = name_heights + quantity_heights
    if all_heights:
        typical_height = sorted(all_heights)[len(all_heights) // 2]
    else:
        typical_height = 16

    # 允许同一行两列 OCR 框有少量纵向偏差，但不跨越相邻商品行。
    row_match_tolerance = max(
        12,
        min(40, typical_height * 0.9)
    )

    used_quantity_indexes = set()

    for name_info in name_candidates:
        possible_matches = [
            (
                abs(name_info["center_y"] - quantity_info["center_y"]),
                index,
                quantity_info
            )
            for index, quantity_info in enumerate(quantity_candidates)
            if index not in used_quantity_indexes
            and abs(
                name_info["center_y"] - quantity_info["center_y"]
            ) <= row_match_tolerance
        ]

        if not possible_matches:
            continue

        possible_matches.sort(key=lambda item: item[0])

        # 若最近的两个数量行距离相同，说明匹配存在歧义，跳过该名称。
        if (
            len(possible_matches) > 1
            and abs(
                possible_matches[0][0] - possible_matches[1][0]
            ) < 1
        ):
            continue

        _, quantity_index, quantity_info = possible_matches[0]
        used_quantity_indexes.add(quantity_index)

        combined_text = (
            f"{name_info['name']}\n"
            f"{quantity_info['quantity']}{quantity_info['unit']}"
        )

        parsed_items = parse_receipt_ocr_text(combined_text)

        if parsed_items:
            candidates.extend(parsed_items)

    # -----------------------------------------------------
    # 保留 OCR 原始文本及分列识别文本，供人工核对
    # -----------------------------------------------------

    recognized_text = full_text.strip()

    if name_text.strip():
        recognized_text += (
            "\n\n【商品名称列识别】\n"
            + name_text.strip()
        )

    if quantity_text.strip():
        recognized_text += (
            "\n\n【数量列识别】\n"
            + quantity_text.strip()
        )

    return {
        "recognized_text": recognized_text,
        "items": candidates
    }


# =========================================================
# 首页
# =========================================================

@main.route("/")
def index():
    """系统首页"""
    family = None
    member_count = 0

    today = date.today()
    total_count = 0
    expiring_count = 0
    expired_count = 0
    fridge_count = 0
    freezer_count = 0
    room_count = 0

    priority_ingredients = []
    low_stock_ingredients = []

    if current_user.is_authenticated:
        membership = get_user_membership()

        if membership:
            family = membership.family

            member_count = FamilyMember.query.filter_by(
                family_id=family.id
            ).count()

            ingredients = Ingredient.query.filter_by(
                family_id=family.id
            ).all()

            three_days_later = today + timedelta(days=3)

            total_count = len(ingredients)

            expiring_count = sum(
                1 for item in ingredients
                if item.expiry_date
                and today <= item.expiry_date <= three_days_later
            )

            expired_count = sum(
                1 for item in ingredients
                if item.expiry_date and item.expiry_date < today
            )

            fridge_count = sum(
                1 for item in ingredients
                if item.storage_location == "冷藏室"
            )

            freezer_count = sum(
                1 for item in ingredients
                if item.storage_location == "冷冻室"
            )

            room_count = sum(
                1 for item in ingredients
                if item.storage_location == "常温区"
            )

            priority_ingredients = sorted(
                [
                    item for item in ingredients
                    if item.expiry_date
                    and item.expiry_date <= three_days_later
                ],
                key=lambda item: item.expiry_date
            )

            low_stock_ingredients = [
                item for item in ingredients
                if normalize_quantity(item.quantity) <= LOW_STOCK_THRESHOLD
            ]

    return render_template(
        "index.html",
        family=family,
        member_count=member_count,
        total_count=total_count,
        expiring_count=expiring_count,
        expired_count=expired_count,
        fridge_count=fridge_count,
        freezer_count=freezer_count,
        room_count=room_count,
        priority_ingredients=priority_ingredients,
        low_stock_ingredients=low_stock_ingredients,
        format_quantity=format_quantity,
        today=today
    )
# =========================================================
# AI 智能管家聊天页面
# =========================================================

@main.route("/ai-chat")
@login_required
def ai_chat():
    """进入独立的 AI 智能管家聊天页面"""
    return render_template("ai_chat.html")


# =========================================================
# AI 智能管家本地问答接口
# =========================================================

@main.route("/api/ai-chat", methods=["POST"])
@login_required
def ai_chat_api():
    """根据当前登录用户所属家庭的真实库存回答问题。"""

    data = request.get_json(silent=True) or {}
    message = data.get("message", "")

    if not isinstance(message, str):
        return jsonify({
            "success": False,
            "reply": "请输入有效的问题。"
        }), 400

    message = message.strip()

    if not message:
        return jsonify({
            "success": False,
            "reply": "请先输入你想问的问题。"
        }), 400

    if len(message) > 300:
        return jsonify({
            "success": False,
            "reply": "问题不能超过300个字符，请简短描述。"
        }), 400
    family = get_user_family()

    if not family:
        return jsonify({
            "success": True,
            "reply": "你目前还没有加入家庭，请先创建家庭或加入已有家庭。"
        })

    try:
        reply = build_ai_chat_response(message, family)

        return jsonify({
            "success": True,
            "reply": reply
        })

    except Exception:
        db.session.rollback()

        return jsonify({
            "success": False,
            "reply": "查询过程中出现了一点问题，请稍后再试。"
        }), 500


# =========================================================
# 小票识别页面
# =========================================================

@main.route("/receipt-ocr")
@login_required
def receipt_ocr():
    """进入小票识别页面。"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    return render_template("receipt_ocr.html", family=family)


# =========================================================
# 本地小票 OCR 识别接口
# =========================================================

@main.route("/api/receipt-ocr", methods=["POST"])
@login_required
def receipt_ocr_api():
    """识别上传的小票图片，仅返回候选结果，不直接写入库存。"""
    family = get_user_family()

    if not family:
        return jsonify({
            "success": False,
            "message": "请先创建家庭或加入已有家庭。"
        }), 400

    uploaded_file = request.files.get("image")

    if not uploaded_file or not uploaded_file.filename:
        return jsonify({
            "success": False,
            "message": "请先选择一张小票图片。"
        }), 400

    image_bytes = uploaded_file.read(RECEIPT_MAX_IMAGE_SIZE + 1)

    if not image_bytes:
        return jsonify({
            "success": False,
            "message": "上传的图片为空，请重新选择。"
        }), 400

    if len(image_bytes) > RECEIPT_MAX_IMAGE_SIZE:
        return jsonify({
            "success": False,
            "message": "图片不能超过8MB，请压缩后重新上传。"
        }), 400

    try:
        result = recognize_receipt_image(image_bytes)

        if not result["recognized_text"]:
            return jsonify({
                "success": False,
                "message": "没有识别到清晰文字，请上传更清晰、完整的小票照片。"
            }), 422

        return jsonify({
            "success": True,
            "message": (
                "识别完成，请逐项核对名称、数量和单位。"
                "识别结果不会自动加入库存。"
            ),
            "recognized_text": result["recognized_text"],
            "items": result["items"]
        })

    except (OSError, ValueError):
        return jsonify({
            "success": False,
            "message": "图片无法读取，请确认上传的是有效的 JPG 或 PNG 图片。"
        }), 400

    except pytesseract.TesseractNotFoundError:
        return jsonify({
            "success": False,
            "message": "本地 OCR 程序暂不可用，请检查 Tesseract 安装情况。"
        }), 500

    except Exception:
        return jsonify({
            "success": False,
            "message": "小票识别失败，请稍后重试或更换清晰的图片。"
        }), 500


# =========================================================
# 小票识别结果批量加入家庭库存
# =========================================================

@main.route("/api/receipt-ocr/save", methods=["POST"])
@login_required
def save_receipt_ingredients():
    """保存用户核对后的小票食材，统一写入当前家庭库存。"""
    family = get_user_family()

    if not family:
        return jsonify({
            "success": False,
            "message": "请先创建家庭或加入已有家庭。"
        }), 400

    data = request.get_json(silent=True) or {}
    items = data.get("items")

    if not isinstance(items, list) or not items:
        return jsonify({
            "success": False,
            "message": "没有可加入冰箱的食材，请先识别或添加商品。"
        }), 400

    if len(items) > 100:
        return jsonify({
            "success": False,
            "message": "一次最多加入100项食材。"
        }), 400

    categories = get_ingredient_categories()
    locations = get_storage_locations()
    prepared_items = []

    unit_aliases = {
        "kg": "千克",
        "公斤": "千克",
        "千克": "千克",
        "g": "克",
        "克": "克",
        "斤": "斤"
    }

    try:
        # 先完整校验所有数据，避免部分成功、部分失败。
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"第{index}项食材格式不正确。")

            name = str(item.get("name", "")).strip()

            if not name:
                raise ValueError(f"第{index}项食材名称不能为空。")

            if len(name) > 100:
                raise ValueError(f"第{index}项食材名称不能超过100个字符。")

            quantity = parse_quantity(item.get("quantity", ""))

            unit = str(item.get("unit", "")).strip()
            unit = unit_aliases.get(unit.lower(), unit)

            if unit not in ALLOWED_INGREDIENT_UNITS:
                raise ValueError(
                    f"第{index}项食材的单位无效，请重新选择。"
                )

            category = str(item.get("category", "其他")).strip()

            if category not in categories:
                raise ValueError(
                    f"第{index}项食材的分类无效，请重新选择。"
                )

            location = str(
                item.get("storage_location", "冷藏室")
            ).strip()

            if location not in locations:
                raise ValueError(
                    f"第{index}项食材的存放位置无效，请重新选择。"
                )

            purchase_text = str(
                item.get("purchase_date") or date.today().isoformat()
            ).strip()

            expiry_text = str(item.get("expiry_date") or "").strip()

            try:
                purchase_date = (
                    date.fromisoformat(purchase_text)
                    if purchase_text else date.today()
                )

                expiry_date = (
                    date.fromisoformat(expiry_text)
                    if expiry_text else None
                )

            except ValueError:
                raise ValueError(
                    f"第{index}项食材的日期格式不正确。"
                )

            if (
                purchase_date
                and expiry_date
                and expiry_date < purchase_date
            ):
                raise ValueError(
                    f"第{index}项食材的保质期不能早于购买日期。"
                )

            prepared_items.append({
                "name": name,
                "quantity": float(quantity),
                "unit": unit,
                "category": category,
                "storage_location": location,
                "purchase_date": purchase_date,
                "expiry_date": expiry_date
            })

        # 所有数据通过校验后，再统一添加到数据库。
        for item in prepared_items:
            ingredient = Ingredient(
                family_id=family.id,
                name=item["name"],
                category=item["category"],
                quantity=item["quantity"],
                unit=item["unit"],
                purchase_date=item["purchase_date"],
                expiry_date=item["expiry_date"],
                storage_location=item["storage_location"],
                remark="通过小票识别加入库存",
                created_by=current_user.id
            )

            db.session.add(ingredient)

        db.session.commit()

        return jsonify({
            "success": True,
            "message": f"已成功将{len(prepared_items)}项食材加入冰箱！",
            "count": len(prepared_items),
            "redirect_url": url_for("main.ingredients")
        })

    except (ValueError, TypeError, InvalidOperation) as error:
        db.session.rollback()

        return jsonify({
            "success": False,
            "message": str(error) or "食材信息有误，请检查后重试。"
        }), 400

    except Exception:
        db.session.rollback()

        return jsonify({
            "success": False,
            "message": "加入冰箱失败，库存没有发生变化，请稍后重试。"
        }), 500


# =========================================================
# 个人中心
# =========================================================

@main.route("/profile")
@login_required
def profile():
    membership = get_user_membership()
    family = membership.family if membership else None

    member_count = 0

    if family:
        member_count = FamilyMember.query.filter_by(
            family_id=family.id
        ).count()

    return render_template(
        "profile.html",
        family=family,
        membership=membership,
        member_count=member_count
    )


# =========================================================
# 家庭成员
# =========================================================

@main.route("/family/members")
@login_required
def family_members():
    membership = get_user_membership()
    family = membership.family if membership else None

    members = []
    member_count = 0

    if family:
        members = FamilyMember.query.filter_by(
            family_id=family.id
        ).order_by(FamilyMember.joined_at.asc()).all()

        member_count = len(members)

    return render_template(
        "family_members.html",
        family=family,
        membership=membership,
        members=members,
        member_count=member_count
    )


@main.route("/family/choose")
@login_required
def choose_family():
    membership = get_user_membership()

    if membership:
        flash("你已经加入一个家庭了。", "info")
        return redirect(url_for("main.index"))

    return render_template("choose_family.html")


@main.route("/family/create", methods=["GET", "POST"])
@login_required
def create_family():
    membership = get_user_membership()

    if membership:
        flash("你已经加入一个家庭，不能重复创建。", "warning")
        return redirect(url_for("main.index"))

    if request.method == "POST":
        family_name = request.form.get("family_name", "").strip()

        if not family_name:
            flash("请输入家庭名称。", "danger")
            return render_template("create_family.html")

        if len(family_name) > 100:
            flash("家庭名称不能超过100个字符。", "danger")
            return render_template("create_family.html")

        try:
            family = Family(
                name=family_name,
                owner_id=current_user.id
            )

            db.session.add(family)
            db.session.flush()

            membership = FamilyMember(
                family_id=family.id,
                user_id=current_user.id,
                role="owner"
            )

            db.session.add(membership)
            db.session.commit()

            flash("家庭创建成功！", "success")
            return redirect(url_for("main.index"))

        except Exception:
            db.session.rollback()
            flash("创建家庭失败，请稍后重试。", "danger")

    return render_template("create_family.html")


@main.route("/family/join", methods=["GET", "POST"])
@login_required
def join_family():
    membership = get_user_membership()

    if membership:
        flash("你已经加入了一个家庭，不能再加入其他家庭。", "warning")
        return redirect(url_for("main.index"))

    if request.method == "POST":
        invite_code = request.form.get("invite_code", "").strip()

        if not invite_code:
            flash("请输入邀请码。", "danger")
            return render_template("join_family.html")

        family = Family.query.filter_by(
            invite_code=invite_code
        ).first()

        if not family:
            flash("邀请码无效，请检查后重试。", "danger")
            return render_template("join_family.html")

        try:
            existing_membership = FamilyMember.query.filter_by(
                family_id=family.id,
                user_id=current_user.id
             ).first()

            if existing_membership:
                flash("你已经是该家庭成员。", "info")
                return redirect(url_for("main.index"))

            new_membership = FamilyMember(
                family_id=family.id,
                user_id=current_user.id,
                role="member"
            )

            db.session.add(new_membership)
            db.session.commit()

            flash(f"成功加入家庭：{family.name}！", "success")
            return redirect(url_for("main.index"))

        except Exception:
            db.session.rollback()
            flash("加入家庭失败，请稍后重试。", "danger")

    return render_template("join_family.html")
# =========================================================
# 食材管理
# =========================================================

@main.route("/ingredients")
@login_required
def ingredients():
    """家庭食材列表"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    ingredient_list = Ingredient.query.filter_by(
        family_id=family.id
    ).order_by(
        Ingredient.expiry_date.asc(),
        Ingredient.created_at.desc()
    ).all()

    return render_template(
        "ingredients.html",
        family=family,
        ingredients=ingredient_list,
        format_quantity=format_quantity
    )


@main.route("/storage-zones")
@login_required
def storage_zones():
    """按冷藏室、冷冻室和常温区查看当前家庭食材。"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    all_ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).order_by(
        Ingredient.expiry_date.asc(),
        Ingredient.created_at.desc()
    ).all()

    fridge_ingredients = [
        item for item in all_ingredients
        if item.storage_location == "冷藏室"
    ]
    freezer_ingredients = [
        item for item in all_ingredients
        if item.storage_location == "冷冻室"
    ]
    room_ingredients = [
        item for item in all_ingredients
        if item.storage_location == "常温区"
    ]

    return render_template(
        "storage_zones.html",
        family=family,
        fridge_ingredients=fridge_ingredients,
        freezer_ingredients=freezer_ingredients,
        room_ingredients=room_ingredients,
        format_quantity=format_quantity
    )


@main.route("/ingredients/add", methods=["GET", "POST"])
@login_required
def add_ingredient():
    """添加家庭食材"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    categories = get_ingredient_categories()
    locations = get_storage_locations()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "其他").strip()
        quantity_text = request.form.get("quantity", "1").strip()
        unit = request.form.get("unit", "").strip()
        purchase_text = request.form.get("purchase_date", "").strip()
        expiry_text = request.form.get("expiry_date", "").strip()
        location = request.form.get("storage_location", "").strip()
        remark = request.form.get("remark", "").strip()

        if not name:
            flash("请输入食材名称。", "danger")
        elif len(name) > 100:
            flash("食材名称不能超过100个字符。", "danger")
        elif category not in categories:
            flash("请选择有效的食材分类。", "danger")
        elif location not in locations:
            flash("请选择有效的存放位置。", "danger")
        elif unit not in ALLOWED_INGREDIENT_UNITS:
            flash("请选择有效的食材单位。", "danger")
        else:
            try:
                quantity = parse_quantity(quantity_text)

                purchase_date = (
                    date.fromisoformat(purchase_text)
                    if purchase_text else None
                )

                expiry_date = (
                    date.fromisoformat(expiry_text)
                    if expiry_text else None
                )

                if purchase_date and expiry_date and expiry_date < purchase_date:
                    raise ValueError

                ingredient = Ingredient(
                    family_id=family.id,
                    name=name,
                    category=category,
                    quantity=float(quantity),
                    unit=unit,
                    purchase_date=purchase_date,
                    expiry_date=expiry_date,
                    storage_location=location,
                    remark=remark or None,
                    created_by=current_user.id
                )

                db.session.add(ingredient)
                db.session.commit()

                flash(f"成功添加食材：{name}！", "success")
                return redirect(url_for("main.ingredients"))

            except (ValueError, TypeError, InvalidOperation):
                db.session.rollback()
                flash("数量或日期格式不正确，请检查后重试。", "danger")

            except Exception:
                db.session.rollback()
                flash("添加食材失败，请稍后重试。", "danger")

    return render_template(
        "add_ingredient.html",
        family=family,
        categories=categories,
        locations=locations
    )


@main.route(
    "/ingredients/<int:ingredient_id>/edit",
    methods=["GET", "POST"]
)
@login_required
def edit_ingredient(ingredient_id):
    """编辑家庭食材"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    ingredient = get_family_ingredient(ingredient_id, family)

    if not ingredient:
        flash("食材不存在或你没有权限操作。", "danger")
        return redirect(url_for("main.ingredients"))

    categories = get_ingredient_categories()
    locations = get_storage_locations()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        quantity_text = request.form.get("quantity", "").strip()
        unit = request.form.get("unit", "").strip()
        purchase_text = request.form.get("purchase_date", "").strip()
        expiry_text = request.form.get("expiry_date", "").strip()
        location = request.form.get("storage_location", "").strip()
        remark = request.form.get("remark", "").strip()

        if not name:
            flash("请输入食材名称。", "danger")
        elif len(name) > 100:
            flash("食材名称不能超过100个字符。", "danger")
        elif category not in categories:
            flash("请选择有效的食材分类。", "danger")
        elif location not in locations:
            flash("请选择有效的存放位置。", "danger")
        elif unit not in ALLOWED_INGREDIENT_UNITS:
            flash("请选择有效的食材单位。", "danger")
        else:
            try:
                quantity = parse_quantity(quantity_text)

                purchase_date = (
                    date.fromisoformat(purchase_text)
                    if purchase_text else None
                )

                expiry_date = (
                    date.fromisoformat(expiry_text)
                    if expiry_text else None
                )

                if purchase_date and expiry_date and expiry_date < purchase_date:
                    raise ValueError

                ingredient.name = name
                ingredient.category = category
                ingredient.quantity = float(quantity)
                ingredient.unit = unit
                ingredient.purchase_date = purchase_date
                ingredient.expiry_date = expiry_date
                ingredient.storage_location = location
                ingredient.remark = remark or None

                db.session.commit()

                flash(f"成功更新食材：{name}！", "success")
                return redirect(url_for("main.ingredients"))

            except (ValueError, TypeError, InvalidOperation):
                db.session.rollback()
                flash("数量或日期格式不正确，请检查后重试。", "danger")

            except Exception:
                db.session.rollback()
                flash("编辑食材失败，请稍后重试。", "danger")

    return render_template(
        "edit_ingredient.html",
        family=family,
        ingredient=ingredient,
        categories=categories,
        locations=locations
    )


@main.route(
    "/ingredients/<int:ingredient_id>/delete",
    methods=["POST"]
)
@login_required
def delete_ingredient(ingredient_id):
    """删除家庭食材"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    ingredient = get_family_ingredient(ingredient_id, family)

    if not ingredient:
        flash("食材不存在或你没有权限操作。", "danger")
        return redirect(url_for("main.ingredients"))

    ingredient_name = ingredient.name

    try:
        ConsumptionRecord.query.filter_by(
            ingredient_id=ingredient.id,
            family_id=family.id
        ).update(
            {"ingredient_id": None},
            synchronize_session=False
        )

        db.session.delete(ingredient)
        db.session.commit()

        flash(f"已删除食材：{ingredient_name}。", "success")

    except Exception:
        db.session.rollback()
        flash("删除食材失败，请稍后重试。", "danger")

    return redirect(url_for("main.ingredients"))


@main.route(
    "/ingredients/<int:ingredient_id>/consume",
    methods=["GET", "POST"]
)
@login_required
def consume_ingredient(ingredient_id):
    """记录食材消耗并扣减库存"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    ingredient = get_family_ingredient(ingredient_id, family)

    if not ingredient:
        flash("食材不存在或你没有权限操作。", "danger")
        return redirect(url_for("main.ingredients"))

    if request.method == "POST":
        quantity_text = request.form.get("quantity", "").strip()
        remark = request.form.get("remark", "").strip()

        try:
            consume_quantity = parse_quantity(quantity_text)

            ingredient = get_family_ingredient(ingredient_id, family)

            if not ingredient:
                flash("该食材已不存在，请刷新页面。", "warning")
                return redirect(url_for("main.ingredients"))

            current_quantity = normalize_quantity(ingredient.quantity)

            if consume_quantity > current_quantity:
                flash(
                    f"库存不足！当前剩余 "
                    f"{format_quantity(current_quantity)} "
                    f"{ingredient.unit}。",
                    "danger"
                )
                return render_template(
                    "consume_ingredient.html",
                    family=family,
                    ingredient=ingredient,
                    format_quantity=format_quantity
                )

            remaining = normalize_quantity(
                current_quantity - consume_quantity
            )

            record = ConsumptionRecord(
                family_id=family.id,
                ingredient_id=ingredient.id,
                ingredient_name=ingredient.name,
                quantity=float(consume_quantity),
                unit=ingredient.unit,
                user_id=current_user.id,
                created_at=datetime.utcnow(),
                remark=remark or None
            )

            db.session.add(record)

            if remaining == 0:
                record.ingredient_id = None
                db.session.delete(ingredient)

                flash(
                    f"{ingredient.name} 已全部消耗完，已从当前库存移除。",
                    "success"
                )
            else:
                ingredient.quantity = float(remaining)

                flash(
                    f"已记录消耗 {format_quantity(consume_quantity)} "
                    f"{ingredient.unit}，剩余 "
                    f"{format_quantity(remaining)} {ingredient.unit}。",
                    "success"
                )

            db.session.commit()
            return redirect(url_for("main.ingredients"))

        except (ValueError, TypeError, InvalidOperation):
            db.session.rollback()
            flash("请输入最多四位小数的有效正数。", "danger")

        except Exception:
            db.session.rollback()
            flash("记录消耗失败，请稍后重试。", "danger")

    return render_template(
        "consume_ingredient.html",
        family=family,
        ingredient=ingredient,
        format_quantity=format_quantity
    )


@main.route("/consumption/history")
@login_required
def consumption_history():
    """查看当前家庭的消耗历史"""
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    records = ConsumptionRecord.query.filter_by(
        family_id=family.id
    ).order_by(
        ConsumptionRecord.created_at.desc()
    ).all()

    return render_template(
        "consumption_history.html",
        family=family,
        records=records,
        format_quantity=format_quantity
    )
# =========================================================
# 家庭食材统计分析
# =========================================================

@main.route("/ingredient-statistics")
@login_required
def ingredient_statistics():
    """查看当前家庭的食材统计分析。"""

    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    today = date.today()
    three_days_later = today + timedelta(days=3)

    # 只查询当前家庭的库存
    ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).all()

    total_count = len(ingredients)

    expired_ingredients = [
        item for item in ingredients
        if item.expiry_date and item.expiry_date < today
    ]

    expiring_ingredients = [
        item for item in ingredients
        if item.expiry_date
        and today <= item.expiry_date <= three_days_later
    ]

    low_stock_ingredients = [
        item for item in ingredients
        if normalize_quantity(item.quantity) <= LOW_STOCK_THRESHOLD
    ]

    # -----------------------------------------------------
    # 食材分类统计
    # -----------------------------------------------------

    category_stats = []

    for category in get_ingredient_categories():
        count = sum(
            1 for item in ingredients
            if item.category == category
        )

        category_stats.append({
            "name": category,
            "count": count
        })

    # -----------------------------------------------------
    # 冰箱分区统计
    # -----------------------------------------------------

    location_stats = []

    for location in get_storage_locations():
        count = sum(
            1 for item in ingredients
            if item.storage_location == location
        )

        location_stats.append({
            "name": location,
            "count": count
        })

    # -----------------------------------------------------
    # 消耗趋势：最近7天、最近30天
    # -----------------------------------------------------

    period = request.args.get("period", "7")

    if period not in ("7", "30"):
        period = "7"

    period_days = int(period)
    start_date = today - timedelta(days=period_days - 1)

    # 当前家庭最近30天的消耗记录
    all_recent_records = ConsumptionRecord.query.filter(
        ConsumptionRecord.family_id == family.id,
        ConsumptionRecord.created_at >= datetime.combine(
            today - timedelta(days=29),
            datetime.min.time()
        )
    ).order_by(
        ConsumptionRecord.created_at.asc()
    ).all()

    # 按日期统计消耗记录次数
    daily_counts = {}

    for offset in range(period_days):
        current_date = start_date + timedelta(days=offset)
        daily_counts[current_date] = 0

    period_records = []

    for record in all_recent_records:
        record_date = record.created_at.date()

        if start_date <= record_date <= today:
            period_records.append(record)

            if record_date in daily_counts:
                daily_counts[record_date] += 1

    trend_labels = [
        current_date.strftime("%m-%d")
        for current_date in daily_counts
    ]

    trend_counts = list(daily_counts.values())

    # -----------------------------------------------------
    # 消耗食材排行
    # 相同食材且单位相同才合并
    # -----------------------------------------------------

    consumption_totals = {}

    for record in period_records:
        key = (record.ingredient_name, record.unit)

        if key not in consumption_totals:
            consumption_totals[key] = Decimal("0")

        consumption_totals[key] += normalize_quantity(record.quantity)

    consumption_ranking = [
        {
            "name": name,
            "unit": unit,
            "quantity": quantity
        }
        for (name, unit), quantity in consumption_totals.items()
    ]

    consumption_ranking.sort(
        key=lambda item: item["quantity"],
        reverse=True
    )

    consumption_ranking = consumption_ranking[:10]

    # -----------------------------------------------------
    # 消耗记录统计
    # -----------------------------------------------------

    total_consumption_records = ConsumptionRecord.query.filter_by(
        family_id=family.id
    ).count()

    period_consumption_count = len(period_records)

    return render_template(
        "ingredient_statistics.html",
        family=family,
        today=today,
        total_count=total_count,
        expired_count=len(expired_ingredients),
        expiring_count=len(expiring_ingredients),
        low_stock_count=len(low_stock_ingredients),
        expired_ingredients=expired_ingredients,
        expiring_ingredients=expiring_ingredients,
        low_stock_ingredients=low_stock_ingredients,
        category_stats=category_stats,
        location_stats=location_stats,
        period=period,
        period_days=period_days,
        trend_labels=trend_labels,
        trend_counts=trend_counts,
        consumption_ranking=consumption_ranking,
        total_consumption_records=total_consumption_records,
        period_consumption_count=period_consumption_count,
        format_quantity=format_quantity
    )


# =========================================================
# 菜谱推荐模块
# =========================================================

@main.route("/recipes")
@login_required
def recipes():
    """根据当前家庭库存推荐菜谱"""

    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    mode = request.args.get("mode", "fridge")

    if mode not in ("fridge", "smart"):
        mode = "fridge"

    family_ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).all()

    all_recipes = Recipe.query.order_by(
        Recipe.id.asc()
    ).all()

    recipe_list = []

    for recipe in all_recipes:
        recipe_ingredients, steps = load_recipe_data(recipe)

        match_result = get_recipe_ingredient_status(
            recipe_ingredients,
            family_ingredients
        )

        if mode == "fridge" and match_result["missing_count"] > 0:
            continue

        recipe_list.append({
            "recipe": recipe,
            "ingredients": match_result["ingredients"],
            "missing_count": match_result["missing_count"],
            "matched_count": match_result["matched_count"],
            "expiring_count": match_result["expiring_count"],
            "steps": steps
        })

    recipe_list.sort(
        key=lambda item: (
            item["missing_count"],
            -item["expiring_count"],
            -item["matched_count"]
        )
    )

    return render_template(
        "recipes.html",
        family=family,
        recipe_list=recipe_list,
        mode=mode
    )


@main.route("/recipes/<int:recipe_id>")
@login_required
def recipe_detail(recipe_id):
    """查看菜谱详情及当前家庭库存情况"""

    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return redirect(url_for("main.choose_family"))

    recipe = db.session.get(Recipe, recipe_id)

    if not recipe:
        flash("菜谱不存在。", "warning")
        return redirect(url_for("main.recipes"))

    family_ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).all()

    recipe_ingredients, steps = load_recipe_data(recipe)

    match_result = get_recipe_ingredient_status(
        recipe_ingredients,
        family_ingredients
    )

    missing_ingredients = [
        item for item in match_result["ingredients"]
        if item["required"] and item["sufficient"] is False
    ]

    return render_template(
        "recipe_detail.html",
        family=family,
        recipe=recipe,
        recipe_ingredients=match_result["ingredients"],
        steps=steps,
        missing_ingredients=missing_ingredients,
        missing_count=match_result["missing_count"],
        matched_count=match_result["matched_count"],
        format_quantity=format_quantity
    )
from app.ingredient_ai import register_ingredient_ai_routes

register_ingredient_ai_routes(main)
