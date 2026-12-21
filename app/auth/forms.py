
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, SubmitField
from wtforms.validators import (
    DataRequired,
    Email,
    Length,
    EqualTo
)


class RegisterForm(FlaskForm):
    """用户注册表单"""

    username = StringField(
        "用户名",
        validators=[
            DataRequired(message="请输入用户名"),
            Length(min=2, max=50, message="用户名长度为2至50个字符")
        ]
    )

    email = StringField(
        "邮箱",
        validators=[
            DataRequired(message="请输入邮箱"),
            Email(message="请输入正确的邮箱地址"),
            Length(max=120, message="邮箱长度不能超过120个字符")
        ]
    )

    password = PasswordField(
        "密码",
        validators=[
            DataRequired(message="请输入密码"),
            Length(min=8, max=128, message="密码长度必须为8至128个字符")
        ]
    )

    confirm_password = PasswordField(
        "确认密码",
        validators=[
            DataRequired(message="请再次输入密码"),
            EqualTo("password", message="两次输入的密码不一致")
        ]
    )

    submit = SubmitField("注册")


class LoginForm(FlaskForm):
    """用户登录表单"""

    email = StringField(
        "邮箱",
        validators=[
            DataRequired(message="请输入邮箱"),
            Email(message="请输入正确的邮箱地址")
        ]
    )

    password = PasswordField(
        "密码",
        validators=[
            DataRequired(message="请输入密码")
        ]
    )

    remember = BooleanField("记住我")

    submit = SubmitField("登录")