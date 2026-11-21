"""Summarize read-only kubectl JSON snapshot. Will not execute commands."""
from __future__ import annotations
import argparse, json
from pathlib import Path
from .k8s_readonly import parse_snapshot

def main():
    p = argparse.ArgumentParser(description='Read-only HPA/EndpointSlice snapshot parser')
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--service-name', default='processing')
    args = p.parse_args()
    raw = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
    result = parse_snapshot(raw, service_name=args.service_name)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('RBAAC_READ_ONLY_SNAPSHOT_PARSED=' + str(out))
    print('LIVE_ACTION_AUTHORIZED=false')

if __name__ == '__main__': main()
