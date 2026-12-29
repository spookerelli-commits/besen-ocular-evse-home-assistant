"""Map the built-in dashboard example to local entity IDs; no HA connection."""

import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
ENTITY = re.compile(r"(?:sensor|binary_sensor|switch|number|time|button|event)\.evse_[a-z0-9_]+")


def render_dashboard(mapping: dict[str, str], *, companion=False) -> dict:
    filename = "companion-dashboard.yaml" if companion else "evse-dashboard.yaml"
    source = (ROOT / "examples" / filename).read_text(encoding="utf-8")
    expected = set(ENTITY.findall(source))
    if not isinstance(mapping, dict) or set(mapping) != expected:
        raise ValueError("Entity map must contain exactly the keys in the distributed example map")
    for placeholder, actual in mapping.items():
        if (not isinstance(actual, str)
                or not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", actual)
                or placeholder.split(".")[0] != actual.split(".")[0]):
            raise ValueError("Every map value must be a nonempty entity ID of the same domain")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Each dashboard placeholder needs a distinct entity ID")
    rendered = ENTITY.sub(lambda match: mapping[match.group()], source)
    return json.loads(rendered)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--companion", action="store_true", help="Use the five-view OCPP companion example")
    args = parser.parse_args()
    try:
        mapping = json.loads(args.map.read_text(encoding="utf-8"))
        dashboard = render_dashboard(mapping, companion=args.companion)
        # Never silently replace a user's existing dashboard or configuration.
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(dashboard, output, indent=2, ensure_ascii=False)
            output.write("\n")
    except (ValueError, TypeError, OSError) as error:
        parser.exit(1, f"Dashboard was not written: {error}\n")
    print("Wrote local dashboard. This tool does not connect to or configure Home Assistant.")


if __name__ == "__main__":
    main()
