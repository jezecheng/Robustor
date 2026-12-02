"""导出真实路由及共享 DTO 组件，供前端生成类型；不为未接线 DTO 虚构路径。"""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode, models_json_schema

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "apps" / "api"))

from app import schemas  # noqa: E402
from app.main import app  # noqa: E402


def export_openapi() -> dict[str, Any]:
    # 独立副本：补组件不修改 FastAPI 的缓存，更不注册 /_contract 等假路由。
    document = deepcopy(app.openapi())
    models: list[tuple[type[BaseModel], JsonSchemaMode]] = []
    for name, model in sorted(vars(schemas).items()):
        if not (
            isinstance(model, type)
            and issubclass(model, BaseModel)
            and model.__module__ == schemas.__name__
        ):
            continue
        # 输入用 validation；响应用 serialization，遵守 exclude/Decimal/输出别名。
        is_response = (
            name.endswith(("Out", "Response", "Brief", "Detail"))
            or issubclass(model, schemas.ORMModel)
            or issubclass(model, schemas.PaginatedOut)
        )
        models.append((model, "serialization" if is_response else "validation"))

    # 一次生成以共享递归/泛型定义；把根 $defs 放进 components，内部 refs 同步指向它。
    _, definitions = models_json_schema(
        models, by_alias=True, ref_template="#/components/schemas/{model}"
    )
    components = document.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in definitions.get("$defs", {}).items():
        # 真实 API 的路径响应及已有组件保持原样，补齐尚未挂路由的 DTO 即可。
        components.setdefault(name, definition)
    return document


if __name__ == "__main__":
    out = REPO / "apps" / "api" / "openapi.json"
    out.write_text(
        json.dumps(export_openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {out}")
