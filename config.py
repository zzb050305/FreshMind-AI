import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

# 兼容不同平台提供的 PostgreSQL 连接地址
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://",
        "postgresql+psycopg://",
        1
    )
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1
    )

# Render 生产环境必须设置独立的 SECRET_KEY
IS_RENDER = os.environ.get("RENDER", "").lower() == "true"

SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()

if IS_RENDER and not SECRET_KEY:
    raise RuntimeError(
        "生产环境缺少 SECRET_KEY，请在 Render 环境变量中设置。"
    )

if not SECRET_KEY:
    SECRET_KEY = "xiaobingjia-development-secret-key"


class Config:
    SECRET_KEY = SECRET_KEY

    SQLALCHEMY_DATABASE_URI = (
        DATABASE_URL
        if DATABASE_URL
        else "sqlite:///" + os.path.join(BASE_DIR, "xiaobingjia.db")
    )

    SQLALCHEMY_TRACK_MODIFICATIONS = False

    SQLALCHEMY_ENGINE_OPTIONS = (
        {
            "pool_pre_ping": True,
            "pool_recycle": 300,
        }
        if DATABASE_URL
        else {}
    )