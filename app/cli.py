import json
import sys

from app.main import RegistryError, compile_registry


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] != "validate-registry":
        print("usage: python -m app.cli validate-registry", file=sys.stderr)
        return 2
    try:
        registry = compile_registry()
    except RegistryError as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "valid": True,
                "skill_count": len(registry.skills),
                "tool_count": len(registry.tools),
                "unknown_tool_ids": [],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
