#!/usr/bin/env python3
"""qengine -> Datadog exporter.

Polls the qengine server's Prometheus endpoint (/metrics), parses the
exposed families (counters, gauges, and per-GPU labelled gauges), and
pushes them to a local Datadog agent over its DogStatsD socket as gauges.

Counters are converted to per-interval rates so dashboard/monitor queries
can treat every series as a rate/gauge and stay correct across restarts.

Run it anywhere that can reach qengine's /metrics (this box reaches it at
localhost:9393 via SSH tunnel) AND has the Datadog agent on 127.0.0.1:8125.

Env overrides:
  QENGINE_METRICS_URL   default http://localhost:9393/metrics
  DD_AGENT_HOST         default 127.0.0.1
  DD_AGENT_PORT         default 8125
  DD_TAGS               extra comma-separated tags (e.g. service=qengine,env=lab)
  POLL_INTERVAL         seconds between scrapes, default 15
"""
import os
import re
import socket
import sys
import time
import urllib.request

METRICS_URL = os.environ.get("QENGINE_METRICS_URL", "http://localhost:9393/metrics")
DD_HOST = os.environ.get("DD_AGENT_HOST", "127.0.0.1")
DD_PORT = int(os.environ.get("DD_AGENT_PORT", "8125"))
DD_TAGS = [t for t in os.environ.get("DD_TAGS", "").split(",") if t]
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "15"))
PREFIX = "qengine."

# metric names that are cumulative counters -> emit per-second rate
COUNTERS = {
    "qengine_generated_tokens_total",
    "qengine_prompt_tokens_total",
    "qengine_cached_tokens_total",
    "qengine_prefill_tokens_total",
    "qengine_requests_total",
    "qengine_energy_joules_total",
}

# simple parser for the prometheus text exposition format we get from qengine
LINE_RE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)({[^}]*})?\s+(\S+)')


def parse_metrics(text):
    """Return {name: {labels: value}}."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        name, labels_str, value = m.groups()
        labels = {}
        if labels_str:
            for part in labels_str[1:-1].split(","):
                k, _, v = part.partition("=")
                labels[k.strip()] = v.strip().strip('"')
        try:
            out.setdefault(name, {})[tuple(sorted(labels.items()))] = float(value)
        except ValueError:
            continue
    return out


def datadog_line(name, value, tags):
    # DogStatsD gauge line: name:value|g|#tag1,tag2
    line = "%s:%f|g" % (name, value)
    if tags:
        line += "|#" + ",".join(tags)
    return line


def send(datagrams, timeout=5):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        payload = "\n".join(datagrams)
        s.sendto(payload.encode(), (DD_HOST, DD_PORT))


def main():
    # keep previous counter values + timestamps to compute deltas
    prev = {}          # metric_name -> {labels: (value, ts)}
    first_pass = True
    while True:
        now = time.time()
        try:
            with urllib.request.urlopen(METRICS_URL, timeout=10) as r:
                parsed = parse_metrics(r.read().decode())
        except Exception as e:
            print("[%s] scrape failed: %s" % (time.strftime("%H:%M:%S"), e), file=sys.stderr)
            time.sleep(POLL_INTERVAL)
            continue

        lines = []
        for name, series in parsed.items():
            for labels, value in series.items():
                base = name[len("qengine_"):] if name.startswith("qengine_") else name
                tags = list(DD_TAGS) + ["%s=%s" % kv for kv in sorted(labels)]
                if name in COUNTERS:
                    key = (name, labels)
                    if key in prev:
                        pv, pts = prev[key]
                        dt = now - pts
                        if dt > 0 and value >= pv:      # monotonic guard
                            lines.append(datadog_line(PREFIX + base + "_rate", (value - pv) / dt, tags))
                    prev[key] = (value, now)
                    if first_pass:
                        continue  # nothing to diff against yet
                lines.append(datadog_line(PREFIX + base, value, tags))

        # drop stale keys (series that disappeared, e.g. a GPU dropped out)
        cutoff = now - 300
        prev = {k: v for k, v in prev.items() if v[1] > cutoff}
        first_pass = False

        if lines:
            try:
                send(lines)
            except OSError as e:
                print("[%s] dogstatsd send failed: %s" % (time.strftime("%H:%M:%S"), e), file=sys.stderr)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()