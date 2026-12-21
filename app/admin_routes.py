
import secrets
import hmac
from functools import wraps
from collections import Counter
from datetime import date, datetime, timedelta

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    request,
    session,
    abort
)
from flask_login import login_required, current_user

from app import db
from app.models import User, Family, Ingredient, RecipeShoppingItem


admin = Blueprint(
    "admin",
    __name__,
    url_prefix="/admin"
)


INGREDIENT_CATEGORIES = [
    "蔬菜水果",
    "肉禽蛋类",
    "水产海鲜",
    "乳制品",
    "主食粮油",
    "饮料零食",
    "调味品",
    "其他"
]

INGREDIENT_UNITS = [
    "克",
    "千克",
    "斤",
    "个",
    "根",
    "颗",
    "只",
    "袋",
    "盒",
    "瓶",
    "包",
    "罐",
    "份"
]

STORAGE_LOCATIONS = [
    "冷藏室",
    "冷冻室",
    "常温区"
]


def super_admin_required(view):
    """仅允许超级管理员访问"""

    @wraps(view)
    @login_required
    def wrapped_view(*args, **kwargs):
        if not current_user.is_super_admin:
            abort(403)

        return view(*args, **kwargs)

    return wrapped_view


def get_admin_csrf_token():
    """生成后台操作专用 CSRF Token"""

    if "admin_csrf_token" not in session:
        session["admin_csrf_token"] = secrets.token_urlsafe(32)

    return session["admin_csrf_token"]


def validate_admin_csrf():
    """验证后台操作请求"""

    expected = session.get("admin_csrf_token", "")
    received = request.form.get("csrf_token", "")

    if not expected or not received:
        abort(400, description="请求验证失败，请刷新页面后重试。")

    if not hmac.compare_digest(expected, received):
        abort(400, description="请求验证失败，请刷新页面后重试。")


@admin.context_processor
def inject_admin_context():
    return {
        "admin_csrf_token": get_admin_csrf_token()
    }


def convert_to_date(value):
    """将日期或时间转换为 date"""

    if value is None:
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    return None


def parse_form_date(value, field_name):
    """解析表单日期，允许为空"""

    value = (value or "").strip()

    if not value:
        return None

    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field_name}格式不正确。")


def build_dashboard_chart_data():
    """生成后台首页图表数据"""

    today = date.today()

    users = User.query.all()
    user_counts = Counter()
    registration_dates = []

    for user in users:
        created = convert_to_date(
            getattr(user, "created_at", None)
        )

        if created:
            user_counts[created] += 1
            registration_dates.append(created)

    if registration_dates:
        start_date = min(registration_dates)
    else:
        start_date = today

    date_labels = []
    date_keys = []

    current_date = start_date

    while current_date <= today:
        date_keys.append(current_date)
        date_labels.append(current_date.strftime("%Y-%m-%d"))
        current_date += timedelta(days=1)

    user_trend = [
        user_counts.get(day, 0)
        for day in date_keys
    ]

    ingredients = Ingredient.query.all()

    category_counts = Counter()
    location_counts = Counter()

    normal_count = 0
    expiring_count = 0
    expired_count = 0
    no_expiry_count = 0

    for ingredient in ingredients:

        category = (
            getattr(ingredient, "category", None)
            or "未分类"
        )

        location = (
            getattr(ingredient, "storage_location", None)
            or "未设置"
        )

        category_counts[category] += 1
        location_counts[location] += 1

        expiry = convert_to_date(
            getattr(ingredient, "expiry_date", None)
        )

        if expiry is None:
            no_expiry_count += 1
        elif expiry < today:
            expired_count += 1
        elif expiry <= today + timedelta(days=7):
            expiring_count += 1
        else:
            normal_count += 1

    return {
        "user_trend": {
            "labels": date_labels,
            "data": user_trend
        },
        "categories": {
            "labels": list(category_counts.keys()),
            "data": list(category_counts.values())
        },
        "locations": {
            "labels": list(location_counts.keys()),
            "data": list(location_counts.values())
        },
        "expiry": {
            "labels": [
                "正常",
                "即将过期",
                "已经过期",
                "未设置保质期"
            ],
            "data": [
                normal_count,
                expiring_count,
                expired_count,
                no_expiry_count
            ]
        }
    }


def get_ingredient_status(ingredient):
    """获取食材保质期状态"""

    expiry = convert_to_date(ingredient.expiry_date)

    if expiry is None:
        return "未设置保质期"

    today = date.today()

    if expiry < today:
        return "已过期"

    if expiry <= today + timedelta(days=7):
        return "即将过期"

    return "正常"


def get_family_or_404(family_id):
    """获取家庭，不存在则返回404"""

    family = db.session.get(Family, family_id)

    if family is None:
        abort(404)

    return family


def get_family_ingredient_or_404(family_id, ingredient_id):
    """同时校验食材ID和家庭ID，防止跨家庭操作"""

    ingredient = Ingredient.query.filter_by(
        id=ingredient_id,
        family_id=family_id
    ).first()

    if ingredient is None:
        abort(404)

    return ingredient


def validate_ingredient_form():
    """验证并整理食材表单"""

    name = request.form.get("name", "").strip()
    category = request.form.get("category", "").strip()
    quantity_text = request.form.get("quantity", "").strip()
    unit = request.form.get("unit", "").strip()
    storage_location = request.form.get(
        "storage_location",
        ""
    ).strip()

    remark = request.form.get("remark", "").strip()

    if not name:
        raise ValueError("请输入食材名称。")

    if len(name) > 100:
        raise ValueError("食材名称不能超过100个字符。")

    if category not in INGREDIENT_CATEGORIES:
        raise ValueError("请选择有效的食材分类。")

    if unit not in INGREDIENT_UNITS:
        raise ValueError("请选择有效的数量单位。")

    if storage_location not in STORAGE_LOCATIONS:
        raise ValueError("请选择有效的存放位置。")

    try:
        quantity = float(quantity_text)
    except (TypeError, ValueError):
        raise ValueError("请输入正确的食材数量。")

    if quantity <= 0:
        raise ValueError("食材数量必须大于0。")

    if quantity > 100000000:
        raise ValueError("食材数量超出允许范围。")

    purchase_date = parse_form_date(
        request.form.get("purchase_date"),
        "购买日期"
    )

    expiry_date = parse_form_date(
        request.form.get("expiry_date"),
        "保质期"
    )

    if (
        purchase_date
        and expiry_date
        and expiry_date < purchase_date
    ):
        raise ValueError("保质期不能早于购买日期。")

    return {
        "name": name,
        "category": category,
        "quantity": quantity,
        "unit": unit,
        "purchase_date": purchase_date,
        "expiry_date": expiry_date,
        "storage_location": storage_location,
        "remark": remark or None
    }


@admin.route("/")
@super_admin_required
def dashboard():
    """后台首页"""

    stats = {
        "users": User.query.count(),
        "active_users": User.query.filter_by(is_active=True).count(),
        "disabled_users": User.query.filter_by(is_active=False).count(),
        "families": Family.query.count(),
        "ingredients": Ingredient.query.count(),
        "shopping_items": RecipeShoppingItem.query.count()
    }

    today = date.today()

    ingredients = Ingredient.query.all()

    stats["expiring_ingredients"] = 0
    stats["expired_ingredients"] = 0

    for ingredient in ingredients:
        expiry = convert_to_date(
            getattr(ingredient, "expiry_date", None)
        )

        if expiry is None:
            continue

        if expiry < today:
            stats["expired_ingredients"] += 1
        elif expiry <= today + timedelta(days=7):
            stats["expiring_ingredients"] += 1

    recent_users = (
        User.query
        .order_by(User.created_at.desc())
        .limit(8)
        .all()
    )

    chart_data = build_dashboard_chart_data()

    return render_template(
        "admin/index.html",
        stats=stats,
        recent_users=recent_users,
        chart_data=chart_data
    )


@admin.route("/users")
@super_admin_required
def users():
    """用户管理"""

    keyword = request.args.get("keyword", "").strip()
    page = request.args.get("page", 1, type=int)

    query = User.query

    if keyword:
        search = f"%{keyword}%"
        query = query.filter(
            db.or_(
                User.username.ilike(search),
                User.email.ilike(search)
            )
        )

    pagination = (
        query
        .order_by(User.created_at.desc())
        .paginate(
            page=max(page, 1),
            per_page=15,
            error_out=False
        )
    )

    return render_template(
        "admin/users.html",
        pagination=pagination,
        keyword=keyword
    )


@admin.route("/users/<int:user_id>/toggle", methods=["POST"])
@super_admin_required
def toggle_user(user_id):
    """启用或禁用普通用户"""

    validate_admin_csrf()

    user = db.session.get(User, user_id)

    if user is None:
        abort(404)

    if user.is_super_admin:
        flash("不能禁用超级管理员账号。", "danger")
        return redirect(url_for("admin.users"))

    if user.id == current_user.id:
        flash("不能禁用当前登录账号。", "danger")
        return redirect(url_for("admin.users"))

    user.is_active = not user.is_active

    try:
        db.session.commit()

        if user.is_active:
            flash(f"用户 {user.username} 已恢复使用。", "success")
        else:
            flash(f"用户 {user.username} 已被禁用。", "success")

    except Exception:
        db.session.rollback()
        flash("操作失败，请稍后重试。", "danger")

    return redirect(
        url_for(
            "admin.users",
            keyword=request.args.get("keyword", ""),
            page=request.args.get("page", 1)
        )
    )


@admin.route("/families")
@super_admin_required
def families():
    """家庭管理"""

    keyword = request.args.get("keyword", "").strip()
    page = request.args.get("page", 1, type=int)

    query = Family.query

    if keyword:
        query = query.filter(
            Family.name.ilike(f"%{keyword}%")
        )

    pagination = (
        query
        .order_by(Family.created_at.desc())
        .paginate(
            page=max(page, 1),
            per_page=15,
            error_out=False
        )
    )

    return render_template(
        "admin/families.html",
        pagination=pagination,
        keyword=keyword
    )


@admin.route("/families/<int:family_id>/ingredients")
@super_admin_required
def family_ingredients(family_id):
    """查看指定家庭的全部食材"""

    family = get_family_or_404(family_id)

    keyword = request.args.get("keyword", "").strip()
    category = request.args.get("category", "").strip()
    location = request.args.get("location", "").strip()
    status = request.args.get("status", "").strip()
    page = request.args.get("page", 1, type=int)

    query = Ingredient.query.filter_by(
        family_id=family.id
    )

    if keyword:
        query = query.filter(
            Ingredient.name.ilike(f"%{keyword}%")
        )

    if category in INGREDIENT_CATEGORIES:
        query = query.filter(
            Ingredient.category == category
        )

    if location in STORAGE_LOCATIONS:
        query = query.filter(
            Ingredient.storage_location == location
        )

    if status == "no_expiry":
        query = query.filter(
            Ingredient.expiry_date.is_(None)
        )
    elif status == "expired":
        query = query.filter(
            Ingredient.expiry_date < date.today()
        )
    elif status == "expiring":
        query = query.filter(
            Ingredient.expiry_date >= date.today(),
            Ingredient.expiry_date <= date.today() + timedelta(days=7)
        )
    elif status == "normal":
        query = query.filter(
            Ingredient.expiry_date > date.today() + timedelta(days=7)
        )

    pagination = (
        query
        .order_by(
            Ingredient.expiry_date.asc(),
            Ingredient.created_at.desc()
        )
        .paginate(
            page=max(page, 1),
            per_page=15,
            error_out=False
        )
    )

    total_count = Ingredient.query.filter_by(
        family_id=family.id
    ).count()

    return render_template(
        "admin/ingredients.html",
        family=family,
        pagination=pagination,
        keyword=keyword,
        selected_category=category,
        selected_location=location,
        selected_status=status,
        categories=INGREDIENT_CATEGORIES,
        locations=STORAGE_LOCATIONS,
        total_count=total_count
    )


@admin.route(
    "/families/<int:family_id>/ingredients/add",
    methods=["GET", "POST"]
)
@super_admin_required
def add_family_ingredient(family_id):
    """为指定家庭新增食材"""

    family = get_family_or_404(family_id)

    if request.method == "POST":
        validate_admin_csrf()

        try:
            data = validate_ingredient_form()

            ingredient = Ingredient(
                family_id=family.id,
                name=data["name"],
                category=data["category"],
                quantity=data["quantity"],
                unit=data["unit"],
                purchase_date=data["purchase_date"],
                expiry_date=data["expiry_date"],
                storage_location=data["storage_location"],
                remark=data["remark"],
                created_by=current_user.id
            )

            db.session.add(ingredient)
            db.session.commit()

            flash(
                f"已成功为家庭「{family.name}」添加食材「{ingredient.name}」。",
                "success"
            )

            return redirect(
                url_for(
                    "admin.family_ingredients",
                    family_id=family.id
                )
            )

        except ValueError as exc:
            flash(str(exc), "danger")

        except Exception:
            db.session.rollback()
            flash("新增食材失败，请稍后重试。", "danger")

    return render_template(
        "admin/ingredient_form.html",
        family=family,
        ingredient=None,
        categories=INGREDIENT_CATEGORIES,
        units=INGREDIENT_UNITS,
        locations=STORAGE_LOCATIONS,
        today=date.today().isoformat()
    )


@admin.route(
    "/families/<int:family_id>/ingredients/<int:ingredient_id>/edit",
    methods=["GET", "POST"]
)
@super_admin_required
def edit_family_ingredient(family_id, ingredient_id):
    """编辑指定家庭中的食材"""

    family = get_family_or_404(family_id)

    ingredient = get_family_ingredient_or_404(
        family.id,
        ingredient_id
    )

    if request.method == "POST":
        validate_admin_csrf()

        try:
            data = validate_ingredient_form()

            ingredient.name = data["name"]
            ingredient.category = data["category"]
            ingredient.quantity = data["quantity"]
            ingredient.unit = data["unit"]
            ingredient.purchase_date = data["purchase_date"]
            ingredient.expiry_date = data["expiry_date"]
            ingredient.storage_location = data["storage_location"]
            ingredient.remark = data["remark"]

            db.session.commit()

            flash(
                f"食材「{ingredient.name}」修改成功。",
                "success"
            )

            return redirect(
                url_for(
                    "admin.family_ingredients",
                    family_id=family.id
                )
            )

        except ValueError as exc:
            flash(str(exc), "danger")

        except Exception:
            db.session.rollback()
            flash("修改食材失败，请稍后重试。", "danger")

    return render_template(
        "admin/ingredient_form.html",
        family=family,
        ingredient=ingredient,
        categories=INGREDIENT_CATEGORIES,
        units=INGREDIENT_UNITS,
        locations=STORAGE_LOCATIONS,
        today=date.today().isoformat()
    )


@admin.route(
    "/families/<int:family_id>/ingredients/<int:ingredient_id>/delete",
    methods=["POST"]
)
@super_admin_required
def delete_family_ingredient(family_id, ingredient_id):
    """删除指定家庭中的食材"""

    validate_admin_csrf()

    family = get_family_or_404(family_id)

    ingredient = get_family_ingredient_or_404(
        family.id,
        ingredient_id
    )

    ingredient_name = ingredient.name

    try:
        db.session.delete(ingredient)
        db.session.commit()

        flash(
            f"已删除食材「{ingredient_name}」。",
            "success"
        )

    except Exception:
        db.session.rollback()
        flash("删除食材失败，请稍后重试。", "danger")

    return redirect(
        url_for(
            "admin.family_ingredients",
            family_id=family.id
        )
    )
