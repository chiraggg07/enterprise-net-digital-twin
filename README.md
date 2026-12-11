# Enterprise Multi-Site Network Digital Twin & CI/CD

A CCNP-level multi-site enterprise network built in **Containerlab (FRR)** with dual-homed eBGP failover, OSPF + BFD, prefix-list/route-map policy enforcement, and **GitHub Actions + Batfish** pre-change validation.

## Topology & Addressing

| Site / Role | Node | ASN | Loopback / LAN | Routing Policy |
|---|---|---|---|---|
| HQ Core | `hq-core` | 65001 | `10.10.0.1/32`, `10.10.10.10/32` | OSPF Area 0 + BFD |
| HQ WAN Edge | `hq-edge` | 65001 | `10.10.0.2/32` | OSPF + Dual eBGP (ISP1 LP 200, ISP2 LP 100 + 3x prepend) |
| ISP-1 (Primary) | `isp1` | 65100 | `198.51.100.254/32` | eBGP Transit + BFD |
| ISP-2 (Backup) | `isp2` | 65200 | `203.0.113.254/32` | eBGP Transit + BFD |
| Branch Edge | `branch-edge` | 65002 | `10.20.0.1/32`, `10.20.1.1/24` | Dual eBGP (ISP1 LP 200, ISP2 LP 100 + 3x prepend) |
| Branch Host | `branch-host` | — | `10.20.1.10/24` | Test client (`ping`/`traceroute` to `10.10.10.10`) |

## Quickstart (Day 1)

```bash
# Deploy the 6-node topology
sudo containerlab deploy -t topology.clab.yml

# Verify BGP on HQ Edge
docker exec -it clab-enterprise-digital-twin-hq-edge vtysh -c "show bgp summary"

# Verify active path from Branch Host -> HQ App (should traverse ISP-1: 198.51.100.5)
docker exec -it clab-enterprise-digital-twin-branch-host traceroute -n 10.10.10.10

# Simulate ISP-1 outage and measure failover to ISP-2 (203.0.113.5)
docker exec -it clab-enterprise-digital-twin-hq-edge vtysh -c "conf t" -c "int eth2" -c "shutdown"

# Tear down
sudo containerlab destroy -t topology.clab.yml
```

## Pre-Change CI/CD Validation (Batfish)

Push this repo to GitHub and open a PR editing any file under `configs/`. The workflow in `.github/workflows/net-ci.yml` spins up Batfish, validates BGP sessions, undefined references, and Branch -> HQ reachability, and posts the report directly on the PR.
