
import base64
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import (
    render_template,
    request,
    jsonify,
    redirect,
    url_for,
    flash,
)
from flask_login import current_user, login_required
from PIL import Image, ImageOps

from app import db
from app.models import Ingredient


logger = logging.getLogger(__name__)

MODEL_NAME = "glm-4.6v-flashx"
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

MAX_IMAGE_SIZE = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000

ALLOWED_MIME_TYPES = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}


def register_ingredient_ai_routes(main):
    """将 AI 食材识别路由注册到现有 main Blueprint。"""

    def get_current_family():
        from app.routes import get_user_family
        return get_user_family()

    def get_categories():
        from app.routes import get_ingredient_categories
        return get_ingredient_categories()

    def get_locations():
        from app.routes import get_storage_locations
        return get_storage_locations()

    def get_units():
        from app.routes import ALLOWED_INGREDIENT_UNITS
        return ALLOWED_INGREDIENT_UNITS

    def normalize_image(upload):
        raw = upload.read(MAX_IMAGE_SIZE + 1)

        if not raw:
            raise ValueError("图片内容为空，请重新上传。")

        if len(raw) > MAX_IMAGE_SIZE:
            raise ValueError("图片不能超过8MB，请压缩后重新上传。")

        try:
            from io import BytesIO

            with Image.open(BytesIO(raw)) as source:
                if source.format not in ("JPEG", "PNG", "WEBP"):
                    raise ValueError("仅支持 JPG、PNG 或 WEBP 图片。")

                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise ValueError("图片分辨率过大，请压缩后重新上传。")

                image = ImageOps.exif_transpose(source)
                image.load()

                if image.mode not in ("RGB", "L"):
                    image = image.convert("RGB")

                if image.mode == "L":
                    image = image.convert("RGB")

                output = BytesIO()
                image.save(
                    output,
                    format="JPEG",
                    quality=88,
                    optimize=True
                )

                return output.getvalue()

        except ValueError:
            raise
        except Exception as error:
            raise ValueError(
                "图片无法读取，请上传有效的 JPG、PNG 或 WEBP 图片。"
            ) from error

    def parse_provider_error(error_body):
        """
        解析智谱 API 错误内容。
        只提取错误信息，不记录 API Key。
        """
        provider_code = ""
        provider_message = ""
        request_id = ""

        try:
            data = json.loads(error_body)

            if isinstance(data, dict):
                error_data = data.get("error", data)

                if isinstance(error_data, dict):
                    provider_code = str(
                        error_data.get("code")
                        or error_data.get("type")
                        or ""
                    )

                    provider_message = str(
                        error_data.get("message")
                        or error_data.get("msg")
                        or ""
                    )

                elif isinstance(error_data, str):
                    provider_message = error_data

                request_id = str(
                    data.get("request_id")
                    or data.get("requestId")
                    or ""
                )

        except (json.JSONDecodeError, TypeError, ValueError):
            provider_message = error_body.strip()

        provider_message = provider_message.strip()
        provider_code = provider_code.strip()

        # 防止错误文本中意外包含密钥。
        api_key = os.environ.get("BIGMODEL_API_KEY", "").strip()

        if api_key:
            provider_message = provider_message.replace(
                api_key,
                "[已隐藏]"
            )

        provider_message = re.sub(
            r"Bearer\s+\S+",
            "Bearer [已隐藏]",
            provider_message,
            flags=re.IGNORECASE
        )

        provider_message = provider_message[:500]

        return provider_code, provider_message, request_id

    def build_api_error_message(status_code, provider_code, provider_message):
        """根据 HTTP 状态码和智谱错误内容生成明确提示。"""

        detail = provider_message or "智谱没有返回具体错误说明。"

        combined = (
            provider_code + " " + provider_message
        ).lower()

        if status_code == 401:
            return (
                "智谱 API Key 身份验证失败（HTTP 401）。"
                "请检查 BIGMODEL_API_KEY 是否正确、是否已失效。"
                f"平台说明：{detail}"
            )

        if status_code == 403:
            return (
                "智谱 API 拒绝了本次调用（HTTP 403）。"
                "请检查账号是否具有该模型的调用权限。"
                f"平台说明：{detail}"
            )

        if status_code == 402:
            return (
                "智谱 API 返回额度或计费限制（HTTP 402）。"
                "本次识别已停止，不会切换收费模型。"
                f"平台说明：{detail}"
            )

        if status_code == 429:
            quota_keywords = (
                "quota",
                "balance",
                "limit exceeded",
                "insufficient",
                "额度",
                "余额",
                "次数",
                "用量",
                "资源包",
            )

            rate_keywords = (
                "rate",
                "frequency",
                "rpm",
                "tpm",
                "qps",
                "并发",
                "频率",
                "过快",
                "请求太多",
            )

            if any(word in combined for word in quota_keywords):
                reason = (
                    "智谱返回 HTTP 429，错误信息更倾向于"
                    "可用额度或调用次数限制。"
                )
            elif any(word in combined for word in rate_keywords):
                reason = (
                    "智谱返回 HTTP 429，错误信息更倾向于"
                    "请求频率或并发限制。"
                )
            else:
                reason = (
                    "智谱返回 HTTP 429，目前无法仅凭状态码"
                    "确定是频率限制还是额度限制。"
                )

            return (
                reason
                + "请根据下面的平台原始错误信息进一步判断。"
                + f"平台说明：{detail}"
            )

        return (
            f"智谱视觉模型请求失败（HTTP {status_code}）。"
            f"平台说明：{detail}"
        )

    def call_vision_model(image_bytes):
        api_key = os.environ.get("BIGMODEL_API_KEY", "").strip()

        if not api_key:
            raise RuntimeError(
                "未读取到 BIGMODEL_API_KEY，请检查 Codespaces Secrets 配置。"
            )

        image_base64 = base64.b64encode(image_bytes).decode("ascii")
        image_url = "data:image/jpeg;base64," + image_base64

        categories = get_categories()
        units = get_units()

        prompt = f"""
你是家庭食材识别助手。请识别图片中清晰可见的食材。

要求：
1. 只识别真实可见的食材，不要把餐具、包装文字或背景物品当作食材。
2. 每种食材单独列出。
3. 根据食材名称选择最合适的分类。
4. 分类只能从以下列表中选择：{categories}
5. 数量只能给出非常保守的估算建议，无法判断时填写空字符串。
6. 不得根据图片编造精确重量、购买日期或保质期。
7. 单位只能从以下列表中选择：{units}
8. 如果数量不确定，quantity 填写空字符串，unit 填写空字符串。
9. 不要把同一种食材的不同个体重复合并成不合理的数量。
10. 只返回 JSON，不要输出 Markdown 或解释文字。

JSON 格式：
{{
  "items": [
    {{
      "name": "西红柿",
      "category": "蔬菜水果",
      "quantity": "",
      "unit": "",
      "confidence": "high"
    }}
  ]
}}

confidence 只能是 high、medium、low。
"""

        payload = {
            "model": MODEL_NAME,
            "temperature": 0.1,
            "max_tokens": 1800,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": image_url
                            }
                        },
                        {
                            "type": "text",
                            "text": prompt
                        }
                    ]
                }
            ]
        }

        body = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(
            API_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                response_data = response.read(2 * 1024 * 1024)

        except urllib.error.HTTPError as error:
            error_body = error.read(8000).decode(
                "utf-8",
                errors="replace"
            )

            provider_code, provider_message, request_id = (
                parse_provider_error(error_body)
            )

            # 终端记录具体错误，绝不记录 API Key。
            logger.warning(
                "智谱视觉模型调用失败：HTTP=%s，模型=%s，"
                "平台错误代码=%s，平台错误=%s，请求ID=%s",
                error.code,
                MODEL_NAME,
                provider_code or "未提供",
                provider_message or "未提供",
                request_id or "未提供",
            )

            message = build_api_error_message(
                error.code,
                provider_code,
                provider_message
            )

            raise RuntimeError(message)

        except urllib.error.URLError as error:
            logger.warning(
                "连接智谱 AI 服务失败：%s",
                str(error.reason)[:300]
            )

            raise RuntimeError(
                "无法连接智谱 AI 服务，请检查网络后重试。"
            ) from error

        try:
            result = json.loads(response_data.decode("utf-8"))

            content = result["choices"][0]["message"]["content"]

            if isinstance(content, list):
                content = "\n".join(
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict)
                )

            content = str(content).strip()

            content = re.sub(
                r"^```(?:json)?\s*",
                "",
                content
            )

            content = re.sub(
                r"\s*```$",
                "",
                content
            )

            parsed = json.loads(content)

            if not isinstance(parsed, dict):
                raise ValueError

            items = parsed.get("items")

            if not isinstance(items, list):
                raise ValueError

            return items

        except (
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            json.JSONDecodeError
        ) as error:
            logger.warning(
                "智谱视觉模型返回内容解析失败：%s",
                str(error)[:300]
            )

            raise RuntimeError(
                "AI 返回结果格式异常，请重新识别。"
            ) from error

    @main.route("/ingredient-photo")
    @login_required
    def ingredient_photo():
        family = get_current_family()

        if not family:
            flash(
                "请先创建家庭或加入已有家庭。",
                "warning"
            )

            return redirect(
                url_for("main.choose_family")
            )

        return render_template(
            "ingredient_photo.html",
            family=family
        )

    @main.route(
        "/api/ingredient-photo/recognize",
        methods=["POST"]
    )
    @login_required
    def ingredient_photo_recognize():
        family = get_current_family()

        if not family:
            return jsonify({
                "success": False,
                "message": "请先创建家庭或加入已有家庭。"
            }), 400

        upload = request.files.get("image")

        if not upload or not upload.filename:
            return jsonify({
                "success": False,
                "message": "请先拍照或选择一张食材图片。"
            }), 400

        try:
            image_bytes = normalize_image(upload)
            raw_items = call_vision_model(image_bytes)

            categories = get_categories()
            units = get_units()

            items = []
            seen = set()

            for raw_item in raw_items[:30]:
                if not isinstance(raw_item, dict):
                    continue

                name = str(
                    raw_item.get("name", "")
                ).strip()

                if not name or len(name) > 100:
                    continue

                if name in seen:
                    continue

                seen.add(name)

                category = str(
                    raw_item.get("category", "其他")
                ).strip()

                if category not in categories:
                    category = "其他"

                quantity = str(
                    raw_item.get("quantity", "")
                ).strip()

                unit = str(
                    raw_item.get("unit", "")
                ).strip()

                if quantity:
                    try:
                        number = Decimal(quantity)

                        if (
                            not number.is_finite()
                            or number <= 0
                            or number > 100000
                        ):
                            raise InvalidOperation

                        quantity = format(
                            number.normalize(),
                            "f"
                        )

                        if unit not in units:
                            quantity = ""
                            unit = ""

                    except (
                        InvalidOperation,
                        ValueError
                    ):
                        quantity = ""
                        unit = ""

                else:
                    unit = ""

                confidence = str(
                    raw_item.get("confidence", "low")
                ).lower()

                if confidence not in (
                    "high",
                    "medium",
                    "low"
                ):
                    confidence = "low"

                items.append({
                    "name": name,
                    "category": category,
                    "quantity": quantity,
                    "unit": unit,
                    "confidence": confidence,
                })

            if not items:
                return jsonify({
                    "success": False,
                    "message": (
                        "没有识别到明确的食材，"
                        "请换一张清晰的照片。"
                    )
                }), 422

            return jsonify({
                "success": True,
                "message": (
                    "识别完成，请核对食材信息。"
                    "识别结果不会自动加入库存。"
                ),
                "items": items,
            })

        except ValueError as error:
            return jsonify({
                "success": False,
                "message": str(error)
            }), 400

        except RuntimeError as error:
            return jsonify({
                "success": False,
                "message": str(error)
            }), 502

        except Exception:
            logger.exception("AI 食材图片识别发生未预期错误")

            return jsonify({
                "success": False,
                "message": "食材识别失败，请稍后重试。"
            }), 500

    @main.route(
        "/api/ingredient-photo/save",
        methods=["POST"]
    )
    @login_required
    def ingredient_photo_save():
        family = get_current_family()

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
                "message": "没有可保存的食材。"
            }), 400

        if len(items) > 30:
            return jsonify({
                "success": False,
                "message": "一次最多保存30项食材。"
            }), 400

        categories = get_categories()
        locations = get_locations()
        units = get_units()

        prepared = []

        try:
            # 第一步：先完整校验所有数据。
            # 任何一项不合格，都不会写入库存。
            for index, item in enumerate(items, start=1):
                if not isinstance(item, dict):
                    raise ValueError(
                        f"第{index}项食材格式不正确。"
                    )

                name = str(
                    item.get("name", "")
                ).strip()

                if not name or len(name) > 100:
                    raise ValueError(
                        f"第{index}项食材名称无效。"
                    )

                quantity_text = str(
                    item.get("quantity", "")
                ).strip()

                try:
                    quantity = Decimal(quantity_text)
                except (
                    InvalidOperation,
                    ValueError
                ):
                    raise ValueError(
                        f"第{index}项食材数量无效。"
                    )

                if (
                    not quantity.is_finite()
                    or quantity <= 0
                    or quantity > 100000
                ):
                    raise ValueError(
                        f"第{index}项食材数量必须大于0。"
                    )

                unit = str(
                    item.get("unit", "")
                ).strip()

                if unit not in units:
                    raise ValueError(
                        f"第{index}项食材单位无效。"
                    )

                category = str(
                    item.get("category", "")
                ).strip()

                if category not in categories:
                    raise ValueError(
                        f"第{index}项食材分类无效。"
                    )

                location = str(
                    item.get("storage_location", "")
                ).strip()

                if location not in locations:
                    raise ValueError(
                        f"第{index}项食材存放位置无效。"
                    )

                purchase_text = str(
                    item.get("purchase_date")
                    or date.today().isoformat()
                ).strip()

                expiry_text = str(
                    item.get("expiry_date") or ""
                ).strip()

                try:
                    purchase_date = date.fromisoformat(
                        purchase_text
                    )

                    expiry_date = (
                        date.fromisoformat(expiry_text)
                        if expiry_text else None
                    )

                except ValueError:
                    raise ValueError(
                        f"第{index}项食材日期格式无效。"
                    )

                if expiry_date and expiry_date < purchase_date:
                    raise ValueError(
                        f"第{index}项食材的保质期不能早于购买日期。"
                    )

                prepared.append({
                    "name": name,
                    "quantity": float(quantity),
                    "unit": unit,
                    "category": category,
                    "storage_location": location,
                    "purchase_date": purchase_date,
                    "expiry_date": expiry_date,
                })

            # 第二步：逐项查找当前家庭是否已有完全匹配的库存。
            # 只有名称、单位、分类、存放位置和保质期全部相同，
            # 才叠加数量。
            for item in prepared:
                existing = Ingredient.query.filter_by(
                    family_id=family.id,
                    name=item["name"],
                    category=item["category"],
                    unit=item["unit"],
                    storage_location=item["storage_location"],
                    expiry_date=item["expiry_date"],
                ).first()

                if existing:
                    # 已有库存：只增加数量，不覆盖原有购买日期、
                    # 保质期、备注及其他库存信息。
                    existing.quantity = (
                        float(existing.quantity)
                        + item["quantity"]
                    )


                else:
                    # 没有完全匹配的库存：新建一条记录。
                    db.session.add(
                        Ingredient(
                            family_id=family.id,
                            name=item["name"],
                            category=item["category"],
                            quantity=item["quantity"],
                            unit=item["unit"],
                            purchase_date=item["purchase_date"],
                            expiry_date=item["expiry_date"],
                            storage_location=item["storage_location"],
                            remark="通过 AI 食材拍照识别加入库存",
                            created_by=current_user.id,
                        )
                    )

            # 第三步：所有项目统一提交。
            db.session.commit()

            return jsonify({
                "success": True,
                "message": (
                    f"成功处理{len(prepared)}项食材！"
                    "匹配到已有库存的项目已自动叠加数量。"
                ),
                "count": len(prepared),
                "redirect_url": url_for("main.ingredients"),
            })

        except (
            ValueError,
            TypeError,
            InvalidOperation
        ) as error:
            db.session.rollback()

            return jsonify({
                "success": False,
                "message": str(error),
            }), 400

        except Exception:
            db.session.rollback()

            logger.exception("AI 食材批量入库失败")

            return jsonify({
                "success": False,
                "message": (
                    "保存失败，库存没有发生变化，"
                    "请稍后重试。"
                ),
            }), 500
