"""Render FRR router configs from inventory/network.yml using templates/frr.conf.j2.

Usage:
  python scripts/render_configs.py          # Render and write configs/<node>/frr.conf
  python scripts/render_configs.py --check  # Fail if configs/ has drifted from inventory/network.yml
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader

REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = REPO_ROOT / "inventory" / "network.yml"
TEMPLATES_DIR = REPO_ROOT / "templates"
CONFIGS_DIR = REPO_ROOT / "configs"


def main() -> int:
    parser = argparse.ArgumentParser(description="Render FRR configs from YAML source of truth.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check for drift between inventory/network.yml and configs/ without writing files.",
    )
    args = parser.parse_args()

    inventory = yaml.safe_load(INVENTORY_PATH.read_text())
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    template = env.get_template("frr.conf.j2")

    drifted: list[str] = []
    for hostname, node in inventory["nodes"].items():
        rendered = template.render(
            frr_version=inventory["frr_version"],
            hostname=hostname,
            node=node,
        )
        target = CONFIGS_DIR / hostname / "frr.conf"

        if args.check:
            current = target.read_text() if target.exists() else ""
            if current != rendered:
                drifted.append(hostname)
                diff = "".join(
                    difflib.unified_diff(
                        current.splitlines(keepends=True),
                        rendered.splitlines(keepends=True),
                        fromfile=f"configs/{hostname}/frr.conf (committed)",
                        tofile=f"configs/{hostname}/frr.conf (expected from inventory/network.yml)",
                    )
                )
                print(diff)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rendered)
            print(f"Rendered {target.relative_to(REPO_ROOT)}")

    if args.check:
        expected_nodes = set(inventory["nodes"].keys())
        orphaned = sorted(
            d.name
            for d in CONFIGS_DIR.iterdir()
            if d.is_dir() and (d / "frr.conf").exists() and d.name not in expected_nodes
        )
        if drifted or orphaned:
            if drifted:
                print(
                    f"\nConfig drift detected on: {', '.join(drifted)}. "
                    "Run `python scripts/render_configs.py` to sync."
                )
            if orphaned:
                print(
                    f"\nOrphaned router config(s) not in inventory/network.yml: {', '.join(orphaned)}."
                )
            return 1
        print("Config drift check PASSED: all configs match inventory/network.yml.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
