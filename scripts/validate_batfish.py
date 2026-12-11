"""Pre-change network validation using Batfish.

Builds a Batfish snapshot from configs/, verifies BGP sessions,
checks for undefined config references, and validates critical
Branch -> HQ reachability. Exits non-zero on failure so GitHub Actions
blocks unsafe PRs.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from pybatfish.client.session import Session
from pybatfish.datamodel import HeaderConstraints

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS_DIR = REPO_ROOT / "configs"


def build_snapshot_dir(tmp_dir: Path) -> Path:
    snap_configs = tmp_dir / "configs"
    snap_configs.mkdir(parents=True, exist_ok=True)
    for node_dir in sorted(CONFIGS_DIR.iterdir()):
        frr_conf = node_dir / "frr.conf"
        if node_dir.is_dir() and frr_conf.exists():
            shutil.copy(frr_conf, snap_configs / f"{node_dir.name}.cfg")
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
