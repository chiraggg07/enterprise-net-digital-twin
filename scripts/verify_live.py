"""Live network verification suite for the Containerlab topology.

Checks:
  1. OSPF adjacency is Full between hq-edge and hq-core
  2. All eBGP sessions are Established on hq-edge and branch-edge
  3. Primary path from branch-host -> HQ App (10.10.10.10) uses ISP-1 (198.51.100.5)
  4. (Optional --failover) Shuts ISP-1 on hq-edge, verifies failover to ISP-2 (203.0.113.5),
     and restores ISP-1 cleanly.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time

PREFIX = "clab-enterprise-digital-twin"


def run_cmd(node: str, cmd: list[str]) -> str:
    full = ["docker", "exec", f"{PREFIX}-{node}", *cmd]
    res = subprocess.run(full, capture_output=True, text=True, check=True)
    return res.stdout


def vtysh_json(node: str, show_cmd: str) -> dict:
    out = run_cmd(node, ["vtysh", "-c", f"{show_cmd} json"])
    return json.loads(out)


def wait_until(check_fn, timeout: int = 30, interval: float = 2.0) -> None:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            check_fn()
            return
        except (AssertionError, subprocess.CalledProcessError, KeyError, json.JSONDecodeError) as exc:
            last_err = exc
            time.sleep(interval)
    raise AssertionError(f"Timed out after {timeout}s: {last_err}") from last_err


def check_ospf() -> None:
    data = vtysh_json("hq-edge", "show ip ospf neighbor")
    neighbors = data.get("neighbors", {})
    assert "10.10.0.1" in neighbors, f"hq-core (10.10.0.1) missing from OSPF neighbors: {neighbors}"
    state = neighbors["10.10.0.1"][0].get("converged", "")
    assert state.startswith("Full"), f"Expected OSPF Full, got: {state}"
    print("[PASS] OSPF hq-edge <-> hq-core is Full")


def check_bgp(node: str, expected_peers: list[str]) -> None:
    data = vtysh_json(node, "show bgp ipv4 unicast summary")
    peers = data.get("peers") or data.get("ipv4Unicast", {}).get("peers", {})
    for peer in expected_peers:
        assert peer in peers, f"{node}: BGP peer {peer} missing"
        state = peers[peer].get("state")
        pfx = peers[peer].get("pfxRcd", 0)
        assert state == "Established", f"{node}: peer {peer} is {state}, expected Established"
        assert pfx >= 1, f"{node}: peer {peer} received {pfx} prefixes, expected >= 1"
    print(f"[PASS] {node}: BGP Established with {', '.join(expected_peers)}")


def check_path(expected_hop: str, label: str) -> None:
    trace = run_cmd("branch-host", ["traceroute", "-n", "-w", "1", "-q", "1", "-m", "8", "10.10.10.10"])
    assert expected_hop in trace, f"{label}: expected hop {expected_hop} not in traceroute:\n{trace}"
    assert "10.10.10.10" in trace, f"{label}: destination 10.10.10.10 not reached:\n{trace}"
    ping = run_cmd("branch-host", ["ping", "-c", "2", "-W", "1", "10.10.10.10"])
    assert re.search(r"\b0% packet loss\b", ping), f"{label}: ping had packet loss:\n{ping}"
    print(f"[PASS] {label}: traffic via {expected_hop}, 0% packet loss")


def check_failover() -> None:
    print("[INFO] Simulating ISP-1 outage (shutting eth2 on hq-edge)...")
    try:
        run_cmd("hq-edge", ["vtysh", "-c", "conf t", "-c", "int eth2", "-c", "shutdown"])
        wait_until(lambda: check_path("203.0.113.5", "Failover path (ISP-2)"), timeout=15, interval=1.0)
    finally:
        print("[INFO] Restoring ISP-1 (no shutdown on hq-edge eth2)...")
        run_cmd("hq-edge", ["vtysh", "-c", "conf t", "-c", "int eth2", "-c", "no shutdown"])
    wait_until(lambda: check_path("198.51.100.5", "Recovered primary path (ISP-1)"), timeout=20, interval=2.0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify live Containerlab network health.")
    parser.add_argument(
        "--failover",
        action="store_true",
        help="Also test live ISP-1 outage failover to ISP-2 and automatic recovery.",
    )
    args = parser.parse_args()

    wait_until(check_ospf)
    wait_until(lambda: check_bgp("hq-edge", ["198.51.100.1", "203.0.113.1"]))
    wait_until(lambda: check_bgp("branch-edge", ["198.51.100.5", "203.0.113.5"]))
    wait_until(lambda: check_path("198.51.100.5", "Primary path (ISP-1)"))

    if args.failover:
        check_failover()

    print("\nAll live network checks PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
