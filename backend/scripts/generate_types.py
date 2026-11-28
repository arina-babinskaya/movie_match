"""Project OpenAPI's JSON request/response shapes into TypeScript."""
import argparse
import json
from pathlib import Path
from typing import Any

from app.main import app

TARGET = Path(__file__).resolve().parents[2] / "frontend/src/contracts.generated.ts"


def ts(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "anyOf" in schema:
        return " | ".join(map(ts, schema["anyOf"]))
    if "enum" in schema:
        return " | ".join(map(json.dumps, schema["enum"]))
    kind = schema["type"]
    if kind == "array":
        return f'Array<{ts(schema["items"])}>'
    if kind == "object":
        required = set(schema.get("required", []))
        fields = [
            f'{json.dumps(name)}{"" if name in required else "?"}: {ts(value)}'
            for name, value in sorted(schema.get("properties", {}).items())
        ]
        return "{ " + "; ".join(fields) + " }"
    return {"integer": "number", "number": "number", "string": "string",
            "boolean": "boolean", "null": "null"}[kind]


def generate() -> str:
    spec = app.openapi()
    lines = ["// Generated from FastAPI OpenAPI. See README.md.", ""]
    for name, schema in sorted(spec["components"]["schemas"].items()):
        lines.append(f"export type {name} = {ts(schema)};")
    lines.extend(["", "export interface Operations {"])
    operations = (operation for path in spec["paths"].values() for operation in path.values())
    for operation in sorted(operations, key=lambda item: item["operationId"]):
        response = operation["responses"].get("200", {}).get("content", {}).get("application/json")
        body = operation.get("requestBody", {}).get("content", {}).get("application/json")
        result = ts(response["schema"]) if response else "void"
        payload = ts(body["schema"]) if body else "undefined"
        lines.append(f'  {operation["operationId"]}: {{ body: {payload}; response: {result} }};')
    lines.extend(["}", ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = generate()
    if args.check:
        if not TARGET.is_file() or TARGET.read_text() != content:
            raise SystemExit("OpenAPI TypeScript types are out of date")
    else:
        TARGET.write_text(content)
