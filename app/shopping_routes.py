from datetime import date
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    redirect,
    url_for,
    flash,
    render_template,
    request
)
from flask_login import login_required, current_user

from app import db
from app.models import Recipe, RecipeShoppingItem, Ingredient

from app.routes import (
    get_user_family,
    load_recipe_data,
    get_recipe_ingredient_status,
    format_quantity,
    parse_quantity,
    get_ingredient_categories,
    get_storage_locations,
    ALLOWED_INGREDIENT_UNITS
)


shopping = Blueprint("shopping", __name__)


def normalize_name(name):
    """统一食材名称的比较方式。"""
    return str(name or "").strip().casefold()


def find_matching_shopping_item(family_id, name, unit):
    """
    在当前家庭中查找同名同单位的采购项目。
    不同单位不进行任何自动换算。
    """
    target_name = normalize_name(name)

    items = RecipeShoppingItem.query.filter_by(
        family_id=family_id,
        unit=unit
    ).order_by(
        RecipeShoppingItem.created_at.asc()
    ).all()

    for item in items:
        if normalize_name(item.ingredient_name) == target_name:
            return item

    return None


def get_current_family_or_redirect():
    family = get_user_family()

    if not family:
        flash("请先创建家庭或加入已有家庭。", "warning")
        return None

    return family


@shopping.route(
    "/recipes/<int:recipe_id>/shopping-list/add",
    methods=["POST"]
)
@login_required
def add_recipe_shopping_items(recipe_id):
    """将菜谱缺少的主要食材加入家庭采购清单。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    recipe = db.session.get(Recipe, recipe_id)

    if not recipe:
        flash("菜谱不存在。", "warning")
        return redirect(url_for("main.recipes"))

    family_ingredients = Ingredient.query.filter_by(
        family_id=family.id
    ).all()

    recipe_ingredients, _ = load_recipe_data(recipe)

    match_result = get_recipe_ingredient_status(
        recipe_ingredients,
        family_ingredients
    )

    added_count = 0
    updated_count = 0

    try:
        for item in match_result["ingredients"]:

            if not item["required"]:
                continue

            if item["sufficient"] is not False:
                continue

            try:
                required_quantity = Decimal(str(item["quantity"]))
                available_quantity = Decimal(
                    str(item["available_quantity"])
                )

                if not required_quantity.is_finite():
                    continue

                if not available_quantity.is_finite():
                    continue

                purchase_quantity = (
                    required_quantity - available_quantity
                )

            except (
                ValueError,
                TypeError,
                ArithmeticError,
                InvalidOperation
            ):
                continue

            if purchase_quantity <= 0:
                continue

            ingredient_name = str(item["name"]).strip()
            unit = str(item["unit"]).strip()

            if not ingredient_name or not unit:
                continue

            existing_item = find_matching_shopping_item(
                family.id,
                ingredient_name,
                unit
            )

            if existing_item:
                existing_item.quantity = float(
                    Decimal(str(existing_item.quantity))
                    + purchase_quantity
                )
                existing_item.is_purchased = False
                updated_count += 1

            else:
                shopping_item = RecipeShoppingItem(
                    family_id=family.id,
                    recipe_id=recipe.id,
                    ingredient_name=ingredient_name,
                    quantity=float(purchase_quantity),
                    unit=unit,
                    is_purchased=False
                )

                db.session.add(shopping_item)
                added_count += 1

        db.session.commit()

        if added_count or updated_count:
            flash(
                f"已加入待采购清单：新增 {added_count} 项，"
                f"合并更新 {updated_count} 项。",
                "success"
            )
        else:
            flash("这道菜没有需要购买的主要食材。", "info")

    except Exception:
        db.session.rollback()
        flash("加入待采购清单失败，请稍后重试。", "danger")

    return redirect(
        url_for("main.recipe_detail", recipe_id=recipe_id)
    )


@shopping.route("/shopping-list")
@login_required
def shopping_list():
    """查看当前家庭采购清单。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    shopping_items = RecipeShoppingItem.query.filter_by(
        family_id=family.id
    ).order_by(
        RecipeShoppingItem.is_purchased.asc(),
        RecipeShoppingItem.created_at.desc()
    ).all()

    return render_template(
        "shopping_list.html",
        family=family,
        shopping_items=shopping_items,
        format_quantity=format_quantity,
        categories=get_ingredient_categories(),
        locations=get_storage_locations(),
        units=ALLOWED_INGREDIENT_UNITS,
        today=date.today().isoformat()
    )


@shopping.route(
    "/shopping-list/add",
    methods=["POST"]
)
@login_required
def add_manual_shopping_item():
    """手动添加采购项目。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    name = request.form.get("ingredient_name", "").strip()
    quantity_text = request.form.get("quantity", "").strip()
    unit = request.form.get("unit", "").strip()

    if not name:
        flash("请输入食材名称。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    if len(name) > 100:
        flash("食材名称不能超过100个字符。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    if unit not in ALLOWED_INGREDIENT_UNITS:
        flash("请选择有效的食材单位。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    try:
        quantity = parse_quantity(quantity_text)

        existing_item = find_matching_shopping_item(
            family.id,
            name,
            unit
        )

        if existing_item:
            existing_item.quantity = float(
                Decimal(str(existing_item.quantity)) + quantity
            )
            existing_item.is_purchased = False

            flash(
                f"已将「{name}」合并到原采购项目，"
                f"当前数量为 {format_quantity(existing_item.quantity)} {unit}。",
                "success"
            )

        else:
            shopping_item = RecipeShoppingItem(
                family_id=family.id,
                recipe_id=None,
                ingredient_name=name,
                quantity=float(quantity),
                unit=unit,
                is_purchased=False
            )

            db.session.add(shopping_item)

            flash(f"已添加采购项目：{name}。", "success")

        db.session.commit()

    except (ValueError, TypeError, InvalidOperation):
        db.session.rollback()
        flash("采购数量无效，请输入正确的正数。", "danger")

    except Exception:
        db.session.rollback()
        flash("添加采购项目失败，请稍后重试。", "danger")

    return redirect(url_for("shopping.shopping_list"))


@shopping.route(
    "/shopping-list/<int:item_id>/toggle",
    methods=["POST"]
)
@login_required
def toggle_shopping_item(item_id):
    """修改采购项目的购买状态。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    item = RecipeShoppingItem.query.filter_by(
        id=item_id,
        family_id=family.id
    ).first()

    if not item:
        flash("采购项目不存在或你没有权限操作。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    try:
        item.is_purchased = (
            request.form.get("is_purchased") == "1"
        )

        db.session.commit()

        if item.is_purchased:
            flash(
                f"已标记「{item.ingredient_name}」为已购买，"
                "请填写入库信息。",
                "success"
            )
        else:
            flash(
                f"已取消「{item.ingredient_name}」的购买状态。",
                "info"
            )

    except Exception:
        db.session.rollback()
        flash("修改购买状态失败，请稍后重试。", "danger")

    return redirect(url_for("shopping.shopping_list"))


@shopping.route(
    "/shopping-list/<int:item_id>/purchase",
    methods=["POST"]
)
@login_required
def purchase_shopping_item(item_id):
    """将已购买的采购项目正式加入家庭库存。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    shopping_item = RecipeShoppingItem.query.filter_by(
        id=item_id,
        family_id=family.id
    ).first()

    if not shopping_item:
        flash("采购项目不存在或你没有权限操作。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    if not shopping_item.is_purchased:
        flash("请先勾选已购买，再办理入库。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    name = shopping_item.ingredient_name

    quantity_text = request.form.get(
        "actual_quantity",
        ""
    ).strip()

    unit = request.form.get(
        "actual_unit",
        ""
    ).strip()

    category = request.form.get(
        "category",
        ""
    ).strip()

    location = request.form.get(
        "storage_location",
        ""
    ).strip()

    purchase_text = request.form.get(
        "purchase_date",
        ""
    ).strip()

    expiry_text = request.form.get(
        "expiry_date",
        ""
    ).strip()

    categories = get_ingredient_categories()
    locations = get_storage_locations()

    if len(name) > 100:
        flash("食材名称无效。", "danger")
        return redirect(url_for("shopping.shopping_list"))

    if unit not in ALLOWED_INGREDIENT_UNITS:
        flash("请选择有效的食材单位。", "danger")
        return redirect(url_for("shopping.shopping_list"))

    if category not in categories:
        flash("请选择有效的食材分类。", "danger")
        return redirect(url_for("shopping.shopping_list"))

    if location not in locations:
        flash("请选择有效的存放位置。", "danger")
        return redirect(url_for("shopping.shopping_list"))

    try:
        quantity = parse_quantity(quantity_text)

        purchase_date = (
            date.fromisoformat(purchase_text)
            if purchase_text else date.today()
        )

        expiry_date = (
            date.fromisoformat(expiry_text)
            if expiry_text else None
        )

        if expiry_date and expiry_date < purchase_date:
            raise ValueError("保质期日期不能早于购买日期")

        ingredient = Ingredient(
            family_id=family.id,
            name=name,
            category=category,
            quantity=float(quantity),
            unit=unit,
            purchase_date=purchase_date,
            expiry_date=expiry_date,
            storage_location=location,
            remark="由待采购清单入库",
            created_by=current_user.id
        )

        db.session.add(ingredient)

        db.session.delete(shopping_item)

        db.session.commit()

        flash(
            f"「{name}」已成功加入家庭库存！",
            "success"
        )

    except (ValueError, TypeError, InvalidOperation) as exc:
        db.session.rollback()

        if str(exc):
            flash(str(exc), "warning")
        else:
            flash("数量或日期格式不正确，请检查后重试。", "warning")

    except Exception:
        db.session.rollback()
        flash("入库失败，请稍后重试。", "danger")

    return redirect(url_for("shopping.shopping_list"))


@shopping.route(
    "/shopping-list/<int:item_id>/delete",
    methods=["POST"]
)
@login_required
def delete_shopping_item(item_id):
    """删除当前家庭采购清单中的项目。"""

    family = get_current_family_or_redirect()

    if not family:
        return redirect(url_for("main.choose_family"))

    shopping_item = RecipeShoppingItem.query.filter_by(
        id=item_id,
        family_id=family.id
    ).first()

    if not shopping_item:
        flash("采购项目不存在或你没有权限操作。", "warning")
        return redirect(url_for("shopping.shopping_list"))

    try:
        db.session.delete(shopping_item)
        db.session.commit()

        flash("已从待采购清单中移除。", "success")

    except Exception:
        db.session.rollback()
        flash("删除失败，请稍后重试。", "danger")

    return redirect(url_for("shopping.shopping_list"))