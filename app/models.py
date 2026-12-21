
from datetime import datetime
import secrets

from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from app import db


class User(UserMixin, db.Model):
    """用户表"""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    # 是否为系统超级管理员，普通注册用户默认没有此权限
    is_super_admin = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    memberships = db.relationship(
        "FamilyMember",
        back_populates="user",
        cascade="all, delete-orphan"
    )

    created_ingredients = db.relationship(
        "Ingredient",
        back_populates="creator",
        foreign_keys="Ingredient.created_by"
    )

    consumption_records = db.relationship(
        "ConsumptionRecord",
        back_populates="user"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Family(db.Model):
    """家庭表"""

    __tablename__ = "families"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)

    invite_code = db.Column(
        db.String(30),
        unique=True,
        nullable=False,
        default=lambda: secrets.token_urlsafe(8)
    )

    owner_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    owner = db.relationship(
        "User",
        foreign_keys=[owner_id]
    )

    members = db.relationship(
        "FamilyMember",
        back_populates="family",
        cascade="all, delete-orphan"
    )

    ingredients = db.relationship(
        "Ingredient",
        back_populates="family",
        cascade="all, delete-orphan"
    )

    consumption_records = db.relationship(
        "ConsumptionRecord",
        back_populates="family",
        cascade="all, delete-orphan"
    )


class FamilyMember(db.Model):
    """家庭成员关系表"""

    __tablename__ = "family_members"

    id = db.Column(db.Integer, primary_key=True)

    family_id = db.Column(
        db.Integer,
        db.ForeignKey("families.id"),
        nullable=False
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    role = db.Column(
        db.String(20),
        default="member",
        nullable=False
    )

    joined_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "family_id",
            "user_id",
            name="unique_family_member"
        ),
        db.CheckConstraint(
            "role IN ('owner', 'admin', 'member')",
            name="check_family_role"
        )
    )

    user = db.relationship(
        "User",
        back_populates="memberships"
    )

    family = db.relationship(
        "Family",
        back_populates="members"
    )


class Ingredient(db.Model):
    """家庭食材表"""

    __tablename__ = "ingredients"

    id = db.Column(db.Integer, primary_key=True)

    family_id = db.Column(
        db.Integer,
        db.ForeignKey("families.id"),
        nullable=False,
        index=True
    )

    name = db.Column(db.String(100), nullable=False)

    category = db.Column(db.String(50), nullable=False, default="其他")

    quantity = db.Column(db.Float, nullable=False, default=1)
    unit = db.Column(db.String(20), nullable=False, default="份")

    purchase_date = db.Column(db.Date, nullable=True)
    expiry_date = db.Column(db.Date, nullable=True, index=True)

    storage_location = db.Column(db.String(50), nullable=True)

    remark = db.Column(db.Text, nullable=True)

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False
    )

    family = db.relationship(
        "Family",
        back_populates="ingredients"
    )

    creator = db.relationship(
        "User",
        back_populates="created_ingredients",
        foreign_keys=[created_by]
    )

    def __repr__(self):
        return f"<Ingredient {self.name}>"


class ConsumptionRecord(db.Model):
    """食材消耗记录表"""

    __tablename__ = "consumption_records"

    id = db.Column(db.Integer, primary_key=True)

    family_id = db.Column(
        db.Integer,
        db.ForeignKey("families.id"),
        nullable=False,
        index=True
    )

    ingredient_id = db.Column(
        db.Integer,
        db.ForeignKey("ingredients.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )

    ingredient_name = db.Column(
        db.String(100),
        nullable=False
    )

    quantity = db.Column(
        db.Float,
        nullable=False
    )

    unit = db.Column(
        db.String(20),
        nullable=False,
        default="份"
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True
    )

    remark = db.Column(db.Text, nullable=True)

    family = db.relationship(
        "Family",
        back_populates="consumption_records"
    )

    user = db.relationship(
        "User",
        back_populates="consumption_records"
    )

    def __repr__(self):
        return (
            f"<ConsumptionRecord "
            f"{self.ingredient_name}: {self.quantity} {self.unit}>"
        )


class Recipe(db.Model):
    """全站共享菜谱表"""

    __tablename__ = "recipes"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(
        db.String(100),
        nullable=False,
        index=True
    )

    image_url = db.Column(
        db.String(500),
        nullable=True
    )

    description = db.Column(
        db.Text,
        nullable=True
    )

    difficulty = db.Column(
        db.String(20),
        nullable=False,
        default="简单"
    )

    cooking_time = db.Column(
        db.Integer,
        nullable=False,
        default=15
    )

    ingredients_json = db.Column(
        db.Text,
        nullable=False
    )

    steps_json = db.Column(
        db.Text,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False
    )

    def __repr__(self):
        return f"<Recipe {self.name}>"


class RecipeShoppingItem(db.Model):
    """家庭待采购食材表"""

    __tablename__ = "recipe_shopping_items"

    id = db.Column(db.Integer, primary_key=True)

    family_id = db.Column(
        db.Integer,
        db.ForeignKey("families.id"),
        nullable=False,
        index=True
    )

    # 菜谱采购保留菜谱关联，手动采购允许为空
    recipe_id = db.Column(
        db.Integer,
        db.ForeignKey("recipes.id"),
        nullable=True,
        index=True
    )

    ingredient_name = db.Column(
        db.String(100),
        nullable=False
    )

    quantity = db.Column(
        db.Float,
        nullable=False
    )

    unit = db.Column(
        db.String(20),
        nullable=False,
        default="份"
    )

    # 是否已购买
    is_purchased = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "family_id",
            "recipe_id",
            "ingredient_name",
            "unit",
            name="unique_recipe_shopping_item"
        ),
    )

    family = db.relationship("Family")
    recipe = db.relationship("Recipe")

    def __repr__(self):
        return (
            f"<RecipeShoppingItem "
            f"{self.ingredient_name}: {self.quantity} {self.unit}>"
        )
