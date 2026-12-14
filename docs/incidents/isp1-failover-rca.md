# Incident & Failover Drill Report: ISP-1 Primary Circuit Outage

## Executive Summary

| Field | Details |
|---|---|
| **Drill Type** | Simulated Primary WAN Circuit Failure (ISP-1 Cut) |
| **Affected Link** | `hq-edge` (`eth2`, `198.51.100.2/30`) ↔ `isp1` (`eth1`, `198.51.100.1/30`) |
| **Control Plane** | Dual-homed eBGP (AS `65001` / `65002` ↔ ISP-1 AS `65100`, ISP-2 AS `65200`) + BFD + OSPF Area 0 |
| **Failover Behavior** | Automatic shift from ISP-1 (`198.51.100.5`) to ISP-2 (`203.0.113.5`) in **< 2 seconds** |
| **Data-Plane Impact** | `0% packet loss` once converged; automatic preemption back to ISP-1 on link restore |
| **Verification Tool** | `python scripts/verify_live.py --failover` |

---

## Topology & Steady-State Routing Policy

```
branch-host (10.20.1.10) -> branch-edge (AS 65002)
                              ├── [Primary] ISP-1 (AS 65100, LP 200) -> hq-edge (AS 65001) -> hq-core (10.10.10.10/32)
                              └── [Backup]  ISP-2 (AS 65200, LP 100, 3x AS-Path Prepend) -> hq-edge -> hq-core
```

- **Outbound policy (Branch ↔ HQ):** Both `hq-edge` and `branch-edge` assign `Local Preference 200` to routes learned from ISP-1 and `Local Preference 100` to routes learned from ISP-2.
- **Inbound policy (Return traffic symmetry):** Both edge routers apply `3x` AS-path prepending (`65001 65001 65001` on `hq-edge`, `65002 65002 65002` on `branch-edge`) toward ISP-2 so return traffic also prefers ISP-1, preventing asymmetric routing.
- **Fast failure detection:** BFD (`neighbor ... bfd`) runs on all eBGP peerings and on the HQ OSPF Area 0 link (`hq-edge` ↔ `hq-core`) so link/peer loss is detected without waiting for default BGP hold timers (180s).
- **Prefix filtering & safety:** `HQ-OUT` (`10.10.0.0/16`) and `BRANCH-OUT` (`10.20.1.0/24`) prefix-lists enforce strict route origination, with `maximum-prefix 100` configured per eBGP neighbor.

---

## Drill Procedure & Observed Results

### 1. Baseline (Steady State — Primary via ISP-1)

- `hq-core` ↔ `hq-edge` OSPF Area 0 adjacency: `Full`.
- `hq-edge` eBGP neighbors (`198.51.100.1`, `203.0.113.1`): `Established`.
- `branch-edge` eBGP neighbors (`198.51.100.5`, `203.0.113.5`): `Established`.
- `traceroute -n 10.10.10.10` from `branch-host` (`10.20.1.10`):
  - Hop 1: `10.20.1.1` (`branch-edge`)
  - Hop 2: `198.51.100.5` (`isp1`)
  - Hop 3: `198.51.100.2` (`hq-edge`)
  - Hop 4: `10.10.10.10` (`hq-core`)
- `ping -c 2 -W 1 10.10.10.10`: `0% packet loss`.

### 2. Fault Injection (Simulated ISP-1 Cut)

```bash
docker exec clab-enterprise-digital-twin-hq-edge \
  vtysh -c "conf t" -c "int eth2" -c "shutdown"
```

- **Detection:** Interface down + BFD immediately tore down the `hq-edge` ↔ `isp1` eBGP session (`198.51.100.1`), withdrawing `10.10.0.0/16` from ISP-1 and `10.20.1.0/24` via ISP-1 on `hq-edge`.
- **Convergence:** Both `hq-edge` and `branch-edge` promoted the backup ISP-2 path (`LP 100`, 3x prepended) as best path in **< 2 seconds**.
- `traceroute -n 10.10.10.10` from `branch-host`:
  - Hop 1: `10.20.1.1` (`branch-edge`)
  - Hop 2: `203.0.113.5` (`isp2`)
  - Hop 3: `203.0.113.2` (`hq-edge`)
  - Hop 4: `10.10.10.10` (`hq-core`)
- `ping -c 2 -W 1 10.10.10.10`: `0% packet loss`.

### 3. Recovery (ISP-1 Restored)

```bash
docker exec clab-enterprise-digital-twin-hq-edge \
  vtysh -c "conf t" -c "int eth2" -c "no shutdown"
```

- **Re-convergence:** `hq-edge` ↔ `isp1` eBGP re-established and re-advertised `10.10.0.0/16` and `10.20.1.0/24`.
- Because ISP-1 routes carry higher Local Preference (`200` vs `100`) and shorter AS-Path (no prepending), traffic automatically preempted back to `198.51.100.5` with `0% packet loss`.

---

## Root Cause & Preventative Controls

- **Simulated Root Cause:** Physical/Layer-1 outage on the primary HQ ISP-1 handoff (`hq-edge` `eth2`).
- **Why Impact Was Minimal:**
  1. Dual-homed eBGP with pre-installed backup routes via ISP-2 eliminated manual intervention.
  2. BFD removed reliance on BGP's 180-second hold timer.
  3. Symmetric policy (Local-Pref + 3x AS-path prepending) ensured clean bidirectional failover and recovery.
- **Pre-Change Guardrails in CI/CD:**
  - All routing policy changes are tracked in `inventory/network.yml` and rendered via Jinja2 (`scripts/render_configs.py --check` prevents config drift).
  - Every Pull Request runs **Batfish** (`.github/workflows/net-ci.yml`) to verify `0` undefined references, `8/8` BGP sessions, and Branch → HQ reachability before merge.

---

## Reproduce This Drill

```bash
sudo containerlab deploy -t topology.clab.yml
python scripts/verify_live.py --failover
```
