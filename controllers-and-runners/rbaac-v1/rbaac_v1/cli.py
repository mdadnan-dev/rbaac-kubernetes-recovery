"""Offline JSONL decision logger (does not touch a Kubernetes cluster)."""
import argparse,json
from pathlib import Path
from .core import Policy,Telemetry,ActionEstimate,decide

def main():
    a=argparse.ArgumentParser()
    a.add_argument('--input',required=True,help='Input JSONL with observation, budget_seconds, estimates')
    a.add_argument('--output',required=True,help='Output decision JSONL; never executes actions')
    args=a.parse_args()
    p=Policy()
    with Path(args.input).open(encoding='utf-8') as reader,Path(args.output).open('w',encoding='utf-8') as writer:
        for number,line in enumerate(reader,1):
            if not line.strip(): continue
            payload=json.loads(line)
            obs=Telemetry(**payload['observation'])
            estimates={k:ActionEstimate(**v) for k,v in payload.get('estimates',{}).items()}
            decision=decide(obs,payload.get('budget_seconds'),estimates,p)
            writer.write(json.dumps({'line':number,'decision':decision.as_dict()},sort_keys=True)+'\n')
    print('RBAAC_V1_OFFLINE_DECISIONS_WRITTEN='+args.output)

if __name__=='__main__':main()
