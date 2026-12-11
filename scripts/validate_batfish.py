"""Pre-change network validation using Batfish.

Builds a Batfish snapshot from configs/, verifies BGP sessions,
checks for undefined config references, and validates critical
Branch -> HQ reachability. Exits non-zero on failure so GitHub Actions
blocks unsafe PRs.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import yaml
from pybatfish.client.session import Session
from pybatfish.datamodel import HeaderConstraints

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS_DIR = REPO_ROOT / "configs"
INVENTORY_PATH = REPO_ROOT / "inventory" / "network.yml"


def build_cumulus_concatenated(hostname: str, node: dict, frr_conf: str) -> str:
    """Wrap FRR config in Batfish's cumulus_concatenated format so Batfish uses its FRR parser."""
    lines = [
        hostname,
        "# This file describes the network interfaces",
    ]
    for iface in node.get("interfaces", []):
        name = iface["name"]
        lines.append(f"auto {name}")
        if name == "lo":
            lines.append("iface lo inet loopback")
        else:
            lines.append(f"iface {name}")
        for ip in iface.get("ips", []):
            lines.append(f"    address {ip}")
        lines.append("")
    lines.extend([
        "# ports.conf --",
        "# frr.conf --",
        frr_conf,
    ])
    return "\n".join(lines)


def build_snapshot_dir(tmp_dir: Path) -> Path:
    inventory = yaml.safe_load(INVENTORY_PATH.read_text())
    snap_configs = tmp_dir / "configs"
    snap_configs.mkdir(parents=True, exist_ok=True)
    for hostname, node in inventory["nodes"].items():
        frr_conf = (CONFIGS_DIR / hostname / "frr.conf").read_text()
        content = build_cumulus_concatenated(hostname, node, frr_conf)
        (snap_configs / f"{hostname}.cfg").write_text(content)
    return tmp_dir


def main() -> int:
    failures: list[str] = []
    report_lines = ["## Network Pre-Change Validation (Batfish)", ""]

    with tempfile.TemporaryDirectory() as tmp:
        snap_dir = build_snapshot_dir(Path(tmp))
        bf = Session(host="localhost")
        bf.set_network("enterprise-digital-twin")
        bf.init_snapshot(str(snap_dir), name="pr-candidate", overwrite=True)

        # 1. Undefined references (e.g. typo in route-map / prefix-list / ACL)
        undef = bf.q.undefinedReferences().answer().frame()
        if not undef.empty:
            failures.append(f"Found {len(undef)} undefined config reference(s).")
            report_lines.append(f"- **Undefined References:** FAIL ({len(undef)})")
        else:
            report_lines.append("- **Undefined References:** PASS (0)")

        # 2. BGP session compatibility / status
        bgp = bf.q.bgpSessionStatus().answer().frame()
        down_bgp = bgp[bgp["Established_Status"] != "ESTABLISHED"]
        if bgp.empty or not down_bgp.empty:
            failures.append(f"{len(down_bgp)} BGP session(s) not ESTABLISHED.")
            report_lines.append(
                f"- **BGP Sessions:** FAIL ({len(bgp) - len(down_bgp)}/{len(bgp)} established)"
            )
        else:
            report_lines.append(f"- **BGP Sessions:** PASS ({len(bgp)}/{len(bgp)} established)")

        # 3. Critical reachability & primary path: Branch LAN (10.20.1.1) -> HQ App (10.10.10.10)
        trace_df = bf.q.traceroute(
            startLocation="branch-edge",
            headers=HeaderConstraints(srcIps="10.20.1.1", dstIps="10.10.10.10"),
        ).answer().frame()

        accepted_paths: list[str] = []
        dispositions: list[str] = []
        if not trace_df.empty:
            for traces in trace_df["Traces"]:
                for trace in traces:
                    dispositions.append(str(trace.disposition))
                    if trace.disposition == "ACCEPTED":
                        hops = [hop.node for hop in trace.hops]
                        accepted_paths.append(" -> ".join(hops))

        if not accepted_paths:
            print("\n--- Batfish Debug: fileParseStatus ---")
            print(bf.q.fileParseStatus().answer().frame().to_string())
            print("\n--- Batfish Debug: ospfEdges ---")
            print(bf.q.ospfEdges().answer().frame().to_string())
            print("\n--- Batfish Debug: hq-edge routes ---")
            print(bf.q.routes(nodes="hq-edge").answer().frame().to_string())
            failures.append(
                f"Branch (10.20.1.1) cannot reach HQ App (10.10.10.10); dispositions={dispositions}"
            )
            report_lines.append(
                f"- **Reachability (Branch -> HQ App):** FAIL (dispositions: `{dispositions}`)"
            )
        else:
            primary_via_isp1 = any("isp1" in p for p in accepted_paths)
            path_str = accepted_paths[0]
            if not primary_via_isp1:
                failures.append(f"Primary path does not traverse ISP-1: {path_str}")
                report_lines.append(
                    f"- **Reachability (Branch -> HQ App):** FAIL (unexpected path: `{path_str}`)"
                )
            else:
                report_lines.append(
                    f"- **Reachability (Branch -> HQ App):** PASS (`{path_str}`)"
                )

    report = "\n".join(report_lines)
    print(report)
    (REPO_ROOT / "batfish_report.md").write_text(report + "\n")

    if failures:
        print("\nValidation failed:", *failures, sep="\n - ")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
