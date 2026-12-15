"""Replace spec/openapi.json with the one from the pinned server tag or commit.

uv run python scripts/sync_spec.py
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

from generate import SPEC, server_pin


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--print-pin", action="store_true", help="emit CI outputs")
    actions.add_argument(
        "--check-release", action="store_true", help="require a tag pin"
    )
    args = parser.parse_args(argv)
    version, ref = server_pin()
    if args.check_release:
        if ref is not None:
            sys.exit(
                "Cannot publish with server-ref. Remove it after the server "
                "release, sync the spec, regenerate and rerun CI."
            )
        return
    if args.print_pin:
        print(f"version={version}\nref={ref or ''}")
        return

    source = ref or f"v{version}"
    url = (
        f"https://raw.githubusercontent.com/ModernRelay/omnigraph/{source}/openapi.json"
    )
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    if json.loads(data)["info"]["version"] != version:
        sys.exit(f"{source}/openapi.json does not match server-version {version}")
    SPEC.write_bytes(data)
    print(f"spec/openapi.json <- {url}", file=sys.stderr)


if __name__ == "__main__":
    main()
