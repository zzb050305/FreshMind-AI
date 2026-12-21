import json
import logging
import os
import re
import urllib.error
import urllib.request

from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import jsonify, request
from flask_login import login_required

from app import db


logger = logging.getLogger(__name__)

MODEL_NAME = "glm-4.6v-flashx"
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

MAX_OUTPUT_TOKENS = 8192
API_TIMEOUT = 120
MAX_RETRIES = 1


class RecipeRecommendationCache(db.Model):
    """每个家庭独立保存最近一批 AI 菜谱推荐。"""

    __tablename__ = "recipe_recommendation_cache"

    id = db.Column(db.Integer, primary_key=True)

    family_id = db.Column(
        db.Integer,
        nullable=False,
        unique=True,
        index=True
    )

    recommendations_json = db.Column(
        db.Text,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )


def _clean_json_text(content):
    """清理模型返回内容，提取 JSON。"""

    if isinstance(content, list):
        parts = []

        for item in content:
            if isinstance(item, dict):
                text = item.get("text", "")

                if text:
                    parts.append(str(text))

        content = "".join(parts)

    content = str(content or "").strip()

    content = re.sub(
        r"^```(?:json)?\s*",
        "",
        content,
        flags=re.IGNORECASE
    )

    content = re.sub(
        r"\s*```$",
        "",
        content
    )

    start = content.find("{")
    end = content.rfind("}")

    if start == -1 or end <= start:
        raise ValueError("AI 返回内容不是完整的 JSON。")

    return content[start:end + 1]


def _decimal(value):
    try:
        if value is None:
            return None

        result = Decimal(str(value).strip())

        if not result.is_finite() or result < 0:
            return None

        return result

    except (InvalidOperation, TypeError, ValueError):
        return None


def _get_inventory(family_id):
    """只获取当前家庭的库存。"""

    from app.models import Ingredient

    ingredients = Ingredient.query.filter_by(
        family_id=family_id
    ).order_by(
        Ingredient.expiry_date.asc()
    ).all()

    inventory = []

    for item in ingredients:
        inventory.append({
            "name": item.name,
            "category": item.category,
            "quantity": str(item.quantity),
            "unit": item.unit,
            "storage_location": item.storage_location,
            "expiry_date": (
                item.expiry_date.isoformat()
                if item.expiry_date else None
            )
        })

    return inventory


def _build_prompt(inventory, compact=False):
    """生成菜谱提示词，精简输出以降低截断概率。"""

    today = datetime.now().date().isoformat()

    inventory_text = json.dumps(
        inventory,
        ensure_ascii=False,
        separators=(",", ":")
    )

    if compact:
        step_requirement = """
每道菜提供3至4个具体步骤。
每个步骤简洁但必须包含实际操作。
"""
        description_requirement = """
简介和推荐理由各用一句话。
"""
    else:
        step_requirement = """
每道菜提供4个具体烹饪步骤。
步骤应包含清洗切配、下锅顺序、火候和熟度判断。
不要使用空泛的步骤。
"""
        description_requirement = """
简介和推荐理由各用一至两句话。
"""

    return f"""
你是“小冰家”的家庭菜谱推荐助手。

当前日期：{today}

当前家庭真实库存：
{inventory_text}

请严格根据上述库存推荐恰好3道适合普通家庭制作的菜。

推荐规则：
1. 优先使用库存已有食材。
2. 优先使用临期食材。
3. 不得虚构库存数量。
4. 不足的食材必须标记为 required=true，并由系统判断是否缺少。
5. 不得擅自进行单位换算。
6. 食材用量符合普通家庭烹饪习惯。
7. 三道菜尽量有所区别。
8. 不推荐无法正常制作的菜。
9. cooking_time 使用整数分钟。
10. quantity 和 unit 使用字符串。
11. required 使用布尔值。
{description_requirement}
{step_requirement}

只允许返回有效 JSON，不要输出 Markdown、解释或其他文字。

JSON 格式：

{{
  "recipes": [
    {{
      "name": "菜名",
      "description": "菜品简介",
      "difficulty": "简单",
      "cooking_time": 25,
      "reason": "推荐理由",
      "ingredients": [
        {{
          "name": "西红柿",
          "quantity": "2",
          "unit": "个",
          "required": true
        }},
        {{
          "name": "鸡蛋",
          "quantity": "3",
          "unit": "个",
          "required": true
        }}
      ],
      "steps": [
        "清洗并切好食材，鸡蛋打散备用。",
        "锅中加油烧热，倒入鸡蛋炒至凝固后盛出。",
        "放入西红柿翻炒至出汁，再加入鸡蛋。",
        "调味后翻炒均匀，确认食材熟透即可出锅。"
      ]
    }}
  ]
}}

必须满足：
- recipes 数组恰好包含3道菜。
- 每道菜至少包含2种食材。
- 每道菜至少包含3个有效步骤。
- 不允许省略任何字段。
- 必须保证 JSON 完整闭合。
"""


def _call_bigmodel(inventory, compact=False):
    """调用智谱 API。"""

    api_key = os.environ.get(
        "BIGMODEL_API_KEY",
        ""
    ).strip()

    if not api_key:
        raise RuntimeError(
            "没有读取到 BIGMODEL_API_KEY，请检查 Codespaces Secrets。"
        )

    payload = {
        "model": MODEL_NAME,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是专业家庭菜谱助手。"
                    "严格返回完整、有效的 JSON。"
                    "不得省略字段，不得输出 JSON 以外的内容。"
                )
            },
            {
                "role": "user",
                "content": _build_prompt(
                    inventory,
                    compact=compact
                )
            }
        ],
        "temperature": 0.5,
        "max_tokens": MAX_OUTPUT_TOKENS
    }

    data = json.dumps(
        payload,
        ensure_ascii=False
    ).encode("utf-8")

    req = urllib.request.Request(
        API_URL,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(
            req,
            timeout=API_TIMEOUT
        ) as response:
            response_data = json.loads(
                response.read().decode("utf-8")
            )

    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode(
            "utf-8",
            errors="replace"
        )

        logger.error(
            "智谱菜谱推荐请求失败，HTTP=%s，响应=%s",
            exc.code,
            error_body[:1500]
        )

        if exc.code == 401:
            raise RuntimeError(
                "智谱 API Key 无效或已失效。"
            )

        if exc.code == 402:
            raise RuntimeError(
                "智谱 API 余额不足或没有可用资源包。"
            )

        if exc.code == 429:
            raise RuntimeError(
                "当前模型请求频率较高，请稍后再试。"
            )

        raise RuntimeError(
            f"智谱 API 请求失败，HTTP 状态码：{exc.code}"
        )

    except urllib.error.URLError:
        logger.exception(
            "智谱菜谱推荐网络请求失败"
        )

        raise RuntimeError(
            "连接智谱 AI 失败，请检查网络后重试。"
        )

    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.exception(
            "智谱 API 返回数据无法解析"
        )

        raise RuntimeError(
            "智谱 API 返回数据异常，请稍后重试。"
        )

    choices = response_data.get("choices") or []

    if not choices:
        logger.error(
            "智谱 API 没有返回 choices，响应=%s",
            str(response_data)[:1500]
        )

        raise RuntimeError(
            "AI 没有返回有效菜谱内容。"
        )

    choice = choices[0]

    finish_reason = choice.get("finish_reason")

    content = choice.get(
        "message", {}
    ).get("content", "")

    if not content:
        raise RuntimeError(
            "AI 返回内容为空，请稍后重试。"
        )

    if finish_reason == "length":
        logger.warning(
            "AI 菜谱输出达到长度上限，准备尝试精简提示词重新生成。"
        )

        return {
            "content": content,
            "truncated": True
        }

    logger.info(
        "AI 菜谱生成完成，finish_reason=%s，输出长度=%s",
        finish_reason,
        len(str(content))
    )

    return {
        "content": content,
        "truncated": False
    }


def _normalize_recipes(content, inventory):
    """检查并整理 AI 返回的三道菜。"""

    data = json.loads(
        _clean_json_text(content)
    )

    if not isinstance(data, dict):
        raise ValueError(
            "AI 返回的菜谱数据格式错误。"
        )

    recipes = data.get("recipes")

    if not isinstance(recipes, list) or len(recipes) != 3:
        raise ValueError(
            "AI 返回的菜谱数量不符合要求。"
        )

    stock = {}

    for item in inventory:
        key = (
            str(item["name"]).strip().lower(),
            str(item["unit"]).strip()
        )

        stock.setdefault(
            key,
            Decimal("0")
        )

        quantity = _decimal(
            item["quantity"]
        )

        if quantity is not None:
            stock[key] += quantity

    normalized = []

    for recipe in recipes:
        if not isinstance(recipe, dict):
            raise ValueError(
                "菜谱数据格式错误。"
            )

        name = str(
            recipe.get("name") or ""
        ).strip()

        if not name:
            raise ValueError(
                "菜谱名称不能为空。"
            )

        description = str(
            recipe.get("description") or ""
        ).strip()

        reason = str(
            recipe.get("reason") or ""
        ).strip()

        difficulty = str(
            recipe.get("difficulty") or "适中"
        ).strip()

        try:
            cooking_time = int(
                recipe.get("cooking_time", 0)
            )
        except (TypeError, ValueError):
            cooking_time = 0

        cooking_time = max(
            1,
            min(cooking_time, 300)
        )

        raw_ingredients = recipe.get(
            "ingredients"
        )

        raw_steps = recipe.get(
            "steps"
        )

        if (
            not isinstance(raw_ingredients, list)
            or len(raw_ingredients) < 2
        ):
            raise ValueError(
                f"{name} 的食材信息不完整。"
            )

        if isinstance(raw_steps, str):
            raw_steps = [
                step.strip()
                for step in re.split(
                    r"\n+|(?<=[。；])",
                    raw_steps
                )
                if step.strip()
            ]

        if not isinstance(raw_steps, list):
            raise ValueError(
                f"{name} 的烹饪步骤格式错误。"
            )

        ingredients = []

        for ingredient in raw_ingredients:
            if not isinstance(ingredient, dict):
                continue

            ingredient_name = str(
                ingredient.get("name") or ""
            ).strip()

            quantity = str(
                ingredient.get("quantity") or ""
            ).strip()

            unit = str(
                ingredient.get("unit") or ""
            ).strip()

            required_value = ingredient.get(
                "required",
                True
            )

            if (
                not ingredient_name
                or not quantity
                or not unit
            ):
                continue

            if isinstance(required_value, bool):
                required = required_value
            else:
                required = str(
                    required_value
                ).strip().lower() not in (
                    "false",
                    "0",
                    "no"
                )

            key = (
                ingredient_name.lower(),
                unit
            )

            requested_quantity = _decimal(
                quantity
            )

            available_quantity = stock.get(
                key,
                Decimal("0")
            )

            if not required:
                status = "optional"

            elif (
                requested_quantity is not None
                and available_quantity >= requested_quantity
            ):
                status = "sufficient"

            else:
                status = "missing"

            ingredients.append({
                "name": ingredient_name[:80],
                "quantity": quantity[:40],
                "unit": unit[:20],
                "required": required,
                "status": status
            })

        steps = []

        for step in raw_steps:
            if isinstance(step, dict):
                step = (
                    step.get("description")
                    or step.get("content")
                    or step.get("step")
                    or ""
                )

            step_text = str(
                step or ""
            ).strip()

            if (
                step_text
                and step_text not in steps
                and len(step_text) >= 4
            ):
                steps.append(
                    step_text[:500]
                )

        if len(ingredients) < 2:
            raise ValueError(
                f"{name} 的有效食材不足。"
            )

        if len(steps) < 3:
            raise ValueError(
                f"{name} 的烹饪步骤不足，无法保证菜谱完整。"
            )

        missing_count = sum(
            1
            for item in ingredients
            if (
                item["required"]
                and item["status"] == "missing"
            )
        )

        normalized.append({
            "name": name[:80],
            "description": description[:300],
            "difficulty": difficulty[:30],
            "cooking_time": cooking_time,
            "reason": reason[:500],
            "ingredients": ingredients,
            "steps": steps[:10],
            "missing_count": missing_count
        })

    return normalized


def _generate_recommendations(inventory):
    """生成推荐；发生截断时自动用精简提示词重试一次。"""

    last_error = None

    for attempt in range(MAX_RETRIES + 1):
        result = _call_bigmodel(
            inventory,
            compact=(attempt > 0)
        )

        if result["truncated"]:
            last_error = "AI 输出达到长度上限。"

            if attempt < MAX_RETRIES:
                logger.warning(
                    "AI 菜谱第一次输出被截断，开始自动重试。"
                )
                continue

            raise RuntimeError(
                "AI 连续两次输出被截断，请稍后重新生成。"
            )

        try:
            return _normalize_recipes(
                result["content"],
                inventory
            )

        except (ValueError, json.JSONDecodeError) as exc:
            last_error = str(exc)

            logger.warning(
                "AI 菜谱内容校验失败，第%s次生成：%s",
                attempt + 1,
                last_error
            )

            if attempt < MAX_RETRIES:
                continue

            raise RuntimeError(
                "AI 返回的菜谱内容不完整，请点击换一批重新生成。"
            )

    raise RuntimeError(
        last_error or "AI 菜谱生成失败。"
    )


def register_recipe_ai_routes(main):
    """注册 AI 菜谱推荐路由及模板缓存变量。"""

    @main.app_context_processor
    def inject_ai_recipe_cache():
        from flask_login import current_user
        from app.routes import get_user_family

        if request.endpoint != "main.recipes":
            return {
                "ai_recipes": [],
                "ai_recipe_created_at": None
            }

        if not current_user.is_authenticated:
            return {
                "ai_recipes": [],
                "ai_recipe_created_at": None
            }

        try:
            family = get_user_family()

            if not family:
                return {
                    "ai_recipes": [],
                    "ai_recipe_created_at": None
                }

            cache = RecipeRecommendationCache.query.filter_by(
                family_id=family.id
            ).first()

            if not cache:
                return {
                    "ai_recipes": [],
                    "ai_recipe_created_at": None
                }

            recommendations = json.loads(
                cache.recommendations_json
            )

            return {
                "ai_recipes": recommendations,
                "ai_recipe_created_at": (
                    cache.created_at.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                )
            }

        except Exception:
            logger.exception(
                "读取 AI 菜谱缓存失败"
            )

            return {
                "ai_recipes": [],
                "ai_recipe_created_at": None
            }

    @main.route(
        "/api/recipe-ai/recommend",
        methods=["POST"]
    )
    @login_required
    def recipe_ai_recommend():
        from app.routes import get_user_family

        family = get_user_family()

        if not family:
            return jsonify({
                "success": False,
                "message": "请先创建家庭或加入已有家庭。"
            }), 400

        try:
            inventory = _get_inventory(
                family.id
            )

            if not inventory:
                return jsonify({
                    "success": False,
                    "message": "当前库存为空，请先添加一些食材。"
                }), 400

            recommendations = _generate_recommendations(
                inventory
            )

            cache = RecipeRecommendationCache.query.filter_by(
                family_id=family.id
            ).first()

            if cache:
                cache.recommendations_json = json.dumps(
                    recommendations,
                    ensure_ascii=False
                )

                cache.created_at = datetime.utcnow()

            else:
                cache = RecipeRecommendationCache(
                    family_id=family.id,
                    recommendations_json=json.dumps(
                        recommendations,
                        ensure_ascii=False
                    ),
                    created_at=datetime.utcnow()
                )

                db.session.add(cache)

            db.session.commit()

            return jsonify({
                "success": True,
                "recipes": recommendations,
                "created_at": cache.created_at.strftime(
                    "%Y-%m-%d %H:%M"
                )
            })

        except RuntimeError as exc:
            db.session.rollback()

            return jsonify({
                "success": False,
                "message": str(exc)
            }), 400

        except Exception:
            db.session.rollback()

            logger.exception(
                "生成 AI 菜谱推荐失败"
            )

            return jsonify({
                "success": False,
                "message": "生成菜谱失败，请稍后重试。"
            }), 500