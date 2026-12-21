
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    request
)
from flask_login import (
    login_user,
    logout_user,
    login_required,
    current_user
)

from app import db
from app.models import User, FamilyMember
from app.auth.forms import RegisterForm, LoginForm


auth = Blueprint("auth", __name__)


def has_family(user):
    """检查用户是否已经加入家庭"""
    return FamilyMember.query.filter_by(
        user_id=user.id
    ).first() is not None


def get_safe_next_page():
    """
    获取安全的站内跳转地址。

    支持：
    1. /admin/
    2. /ingredients/
    3. http://localhost:5000/admin/
    4. 当前公网域名下的完整 URL

    对完整 URL 只提取站内路径，不跳转到其他域名。
    """

    next_page = request.args.get("next", "").strip()

    if not next_page:
        return None

    try:
        parsed = urlsplit(next_page)

        if not parsed.path.startswith("/"):
            return None

        if parsed.path.startswith("//"):
            return None

        if "\\" in parsed.path:
            return None

        if parsed.scheme or parsed.netloc:
            hostname = (parsed.hostname or "").lower()
            current_host = request.host.split(":")[0].lower()

            allowed_hosts = {
                current_host,
                "localhost",
                "127.0.0.1"
            }

            if hostname not in allowed_hosts:
                return None

        return parsed.path + (
            "?" + parsed.query if parsed.query else ""
        )

    except (ValueError, TypeError):
        return None


def redirect_after_login(user):
    """根据登录用户和原始访问地址决定跳转位置"""

    next_page = get_safe_next_page()

    # 用户原本访问的是后台
    if next_page:
        next_path = urlsplit(next_page).path.rstrip("/")

        if next_path == "/admin" or next_path.startswith("/admin/"):
            if user.is_super_admin:
                return redirect(url_for("admin.dashboard"))

            flash("你没有权限访问后台管理。", "danger")

            if has_family(user):
                return redirect(url_for("main.index"))

            return redirect(url_for("main.choose_family"))

        # 其他站内页面
        if has_family(user):
            return redirect(next_page)

    # 没有家庭的用户需要先选择家庭
    if not has_family(user):
        return redirect(url_for("main.choose_family"))

    return redirect(url_for("main.index"))


@auth.route("/register", methods=["GET", "POST"])
def register():
    """用户注册"""

    if current_user.is_authenticated:
        if has_family(current_user):
            return redirect(url_for("main.index"))

        return redirect(url_for("main.choose_family"))

    form = RegisterForm()

    if form.validate_on_submit():
        username = form.username.data.strip()
        email = form.email.data.strip().lower()

        if User.query.filter_by(username=username).first():
            flash("这个用户名已经被使用，请更换一个。", "danger")
            return render_template("register.html", form=form)

        if User.query.filter_by(email=email).first():
            flash("这个邮箱已经注册，请直接登录。", "danger")
            return render_template("register.html", form=form)

        try:
            user = User(
                username=username,
                email=email
            )

            user.set_password(form.password.data)

            db.session.add(user)
            db.session.commit()

            login_user(user)

            flash(
                "注册成功！请选择创建家庭或加入已有家庭。",
                "success"
            )

            return redirect(url_for("main.choose_family"))

        except Exception:
            db.session.rollback()
            flash("注册失败，请稍后重试。", "danger")

    return render_template("register.html", form=form)


@auth.route("/login", methods=["GET", "POST"])
def login():
    """用户登录"""

    # 已登录用户访问登录页面时，也要处理原始访问地址
    if current_user.is_authenticated:
        return redirect_after_login(current_user)

    form = LoginForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()

        user = User.query.filter_by(email=email).first()

        if (
            user
            and user.is_active
            and user.check_password(form.password.data)
        ):
            login_user(
                user,
                remember=form.remember.data
            )

            # 管理员访问后台时，优先进入后台
            next_page = get_safe_next_page()

            if next_page:
                next_path = urlsplit(next_page).path.rstrip("/")

                if next_path == "/admin" or next_path.startswith("/admin/"):
                    if user.is_super_admin:
                        flash(
                            f"欢迎回来，{user.username}！",
                            "success"
                        )

                        return redirect(
                            url_for("admin.dashboard")
                        )

                    flash(
                        "你没有权限访问后台管理。",
                        "danger"
                    )

                    if has_family(user):
                        return redirect(url_for("main.index"))

                    return redirect(url_for("main.choose_family"))

            # 普通用户原有登录流程
            if not has_family(user):
                flash(
                    "欢迎回来！请先创建家庭或加入已有家庭。",
                    "info"
                )

                return redirect(
                    url_for("main.choose_family")
                )

            flash(
                f"欢迎回来，{user.username}！",
                "success"
            )

            return redirect_after_login(user)

        flash(
            "邮箱或密码错误，请重新输入。",
            "danger"
        )

    return render_template(
        "login.html",
        form=form
    )


@auth.route("/logout", methods=["POST"])
@login_required
def logout():
    """退出登录"""

    logout_user()

    flash(
        "你已安全退出登录。",
        "success"
    )

    return redirect(url_for("auth.login"))
