#!/bin/sh
# Pitwall: the Workspace (open-terminal container, 172.30.0.10) may reach the internet and nothing else.
# The model drives that sandbox and reads web pages, so it must not open connections to: the Oracle metadata
# service (169.254.169.254 hands out the VM's instance-principal credentials), the tailnet (100.64.0.0/10:
# MEDIASERVER, WORKSTATION, ...), private ranges (the VCN, the host, Open WebUI and other containers).
# Replies to connections Open WebUI makes to it are allowed.
#
# Where: one stateful chain in mangle PREROUTING. That runs before routing, so it covers forwarded traffic, traffic
# to the host itself, and (with br_netfilter on) traffic between containers on the same bridge; and it can't be
# overtaken by Tailscale's ts-forward, which tailscaled re-inserts at the top of filter FORWARD on every start.
# Idempotent; run by pitwall-workspace-firewall.service after Docker.
set -eu
WS=172.30.0.10

# Bridged (same-network) container traffic only passes iptables with br_netfilter. Docker's own rules still
# accept traffic inside each bridge, so this changes nothing for the other containers.
modprobe br_netfilter
sysctl -q -w net.bridge.bridge-nf-call-iptables=1

iptables -t mangle -D PREROUTING -s "$WS" -j PITWALL-WS 2>/dev/null || true
iptables -t mangle -N PITWALL-WS 2>/dev/null || iptables -t mangle -F PITWALL-WS
iptables -t mangle -A PITWALL-WS -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
for net in 169.254.0.0/16 100.64.0.0/10 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8 0.0.0.0/8 224.0.0.0/4; do
  iptables -t mangle -A PITWALL-WS -d "$net" -j DROP
done
iptables -t mangle -A PITWALL-WS -j RETURN
iptables -t mangle -I PREROUTING 1 -s "$WS" -j PITWALL-WS

# Clean up the first version (filter table), if present.
iptables -D DOCKER-USER -s "$WS" -j PITWALL-WS 2>/dev/null || true
iptables -D INPUT -s "$WS" -j PITWALL-WS-IN 2>/dev/null || true
iptables -F PITWALL-WS 2>/dev/null && iptables -X PITWALL-WS 2>/dev/null || true
iptables -F PITWALL-WS-IN 2>/dev/null && iptables -X PITWALL-WS-IN 2>/dev/null || true

echo "workspace firewall applied for $WS"
