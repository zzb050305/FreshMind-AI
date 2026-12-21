import json

from app import create_app, db
from app.models import Recipe
from app.recipe_data import RECIPES


def seed_recipes():
    app = create_app()

    with app.app_context():
        added_count = 0
        skipped_count = 0

        for data in RECIPES:
            existing_recipe = Recipe.query.filter_by(
                name=data["name"]
            ).first()

            if existing_recipe:
                print(f"已存在，跳过：{data['name']}")
                skipped_count += 1
                continue

            recipe = Recipe(
                name=data["name"],
                image_url=data.get("image_url"),
                description=data.get("description"),
                difficulty=data.get("difficulty", "简单"),
                cooking_time=data.get("cooking_time", 15),
                ingredients_json=json.dumps(
                    data["ingredients"],
                    ensure_ascii=False
                ),
                steps_json=json.dumps(
                    data["steps"],
                    ensure_ascii=False
                )
            )

            db.session.add(recipe)
            added_count += 1

        db.session.commit()

        print("\n菜谱录入完成！")
        print(f"本次新增：{added_count} 道")
        print(f"已存在跳过：{skipped_count} 道")
        print(f"数据库菜谱总数：{Recipe.query.count()} 道")


if __name__ == "__main__":
    seed_recipes()
