from __future__ import annotations

from typing import Any



class SchemaValidationError(ValueError):
    """Raised when capability arguments do not match their declared schema."""


def validate(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Validate the small JSON-Schema subset used by DarLLM capabilities."""
    if not schema:
        return
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise SchemaValidationError(f"{path} must be an object")
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaValidationError(f"{path}.{key} is required")
        properties = schema.get("properties", {})
        for key, child in properties.items():
            if key in value:
                validate(value[key], child, f"{path}.{key}")
        if schema.get("additionalProperties", True) is False:
            unknown = [key for key in value if key not in properties]
            if unknown:
                raise SchemaValidationError(
                    f"{path} contains unknown fields: {', '.join(map(str, unknown))}"
                )
        return
    if expected == "array":
        if not isinstance(value, list):
            raise SchemaValidationError(f"{path} must be an array")
        item_schema = schema.get("items")
        if item_schema:
            for index, item in enumerate(value):
                validate(item, item_schema, f"{path}[{index}]")
        return
    checks = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
    }
    if expected in checks:
        valid = isinstance(value, checks[expected])
        if expected == "integer" and isinstance(value, bool):
            valid = False
        if not valid:
            raise SchemaValidationError(f"{path} must be {expected}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaValidationError(f"{path} must be one of {schema['enum']}")

def coerce_arguments(value: Any, schema: dict[str, Any], path: str = "$") -> dict[str, Any]:
    """Normalize common model-generated argument shapes using only the schema."""
    if not isinstance(value, dict):
        raise SchemaValidationError(f"{path} must be an object")
    properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
    required = list(schema.get("required", [])) if isinstance(schema, dict) else []
    result = dict(value)
    missing = [name for name in required if name not in result]
    if missing and len(missing) == 1 and len(result) == 1:
        field = missing[0]
        source = next(iter(result.values()))
        if field in properties:
            result = {field: source}
    for name, child in properties.items():
        if name not in result:
            continue
        if result[name] is None and name not in required:
            del result[name]  # Models write null for "not given"; as text it would become "None".
            continue
        result[name] = _coerce_value(result[name], child, f"{path}.{name}")
    return result


def _coerce_value(value: Any, schema: dict[str, Any], path: str) -> Any:
    expected = schema.get("type") if isinstance(schema, dict) else None
    if expected == "string" and not isinstance(value, str):
        return str(value)
    if expected == "integer" and isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return value
    if expected == "number" and isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    if expected == "boolean" and isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "false"}:
            return lowered == "true"
    if expected == "array" and isinstance(value, tuple):
        return list(value)
    return value

