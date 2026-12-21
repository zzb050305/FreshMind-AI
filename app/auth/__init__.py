
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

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

    # 加载用户模型
    from app.models import User

    # 根据用户 ID 从数据库读取登录用户
    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    # 注册首页蓝图
    from app.routes import main
    app.register_blueprint(main)

    # 注册认证蓝图
    from app.auth.routes import auth
    app.register_blueprint(auth)

    # 创建数据库表
    with app.app_context():
        db.create_all()

    return app
