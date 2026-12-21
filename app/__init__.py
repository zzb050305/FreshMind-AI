
import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from sqlalchemy import inspect, text

from config import Config

db = SQLAlchemy()
login_manager = LoginManager()


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    db.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "请先登录后再访问。"
    login_manager.login_message_category = "warning"

    from app.models import (
        User,
        Family,
        FamilyMember,
        Ingredient,
        ConsumptionRecord,
        Recipe,
        RecipeShoppingItem
    )

    from app.recipe_ai import (
        RecipeRecommendationCache,
        register_recipe_ai_routes
    )

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    from app.routes import main

    register_recipe_ai_routes(main)
    app.register_blueprint(main)

    from app.auth.routes import auth
    app.register_blueprint(auth)

    from app.shopping_routes import shopping
    app.register_blueprint(shopping)

    # 注册超级管理员后台
    from app.admin_routes import admin
    app.register_blueprint(admin)

    with app.app_context():
        db.create_all()

        # 为旧数据库增加超级管理员字段
        inspector = inspect(db.engine)

        if "users" in inspector.get_table_names():
            user_columns = {
                column["name"]
                for column in inspector.get_columns("users")
            }

            if "is_super_admin" not in user_columns:
                db.session.execute(
                    text(
                        """
                        ALTER TABLE users
                        ADD COLUMN is_super_admin
                        BOOLEAN NOT NULL DEFAULT FALSE
                        """
                    )
                )
                db.session.commit()

                app.logger.info(
                    "数据库迁移完成：users.is_super_admin"
                )

        # 根据环境变量初始化唯一超级管理员
        admin_email = os.environ.get(
            "SUPER_ADMIN_EMAIL",
            ""
        ).strip().lower()

        if admin_email:
            admin_user = User.query.filter(
                db.func.lower(User.email) == admin_email
            ).first()

            if admin_user:
                db.session.execute(
                    text(
                        """
                        UPDATE users
                        SET is_super_admin = FALSE
                        """
                    )
                )

                admin_user.is_super_admin = True
                db.session.commit()

                app.logger.info(
                    "超级管理员初始化完成。"
                )
            else:
                app.logger.warning(
                    "指定的超级管理员邮箱尚未注册，暂未设置管理员。"
                )

    return app
