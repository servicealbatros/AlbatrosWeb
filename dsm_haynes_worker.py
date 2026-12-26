"""Read an existing DSM document's Haynes times; output a local JSON report only."""
import argparse
import asyncio
import json
from pathlib import Path
from dsm_haynes import read_times, identifier, vin_value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transaction-id', required=True, type=identifier)
    parser.add_argument('--vin', required=True, type=vin_value)
    parser.add_argument('--query', required=True)
    parser.add_argument('--gearbox', default='')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = asyncio.run(read_times(args.transaction_id, args.vin, args.query, gearbox=args.gearbox))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    # Do not log VINs, account identifiers, cookies, headers or source bodies.
    print(json.dumps({'status': result['status'], 'read_only': True,
                      'resolved_count': len(result.get('resolved_operations') or [])}))


if __name__ == '__main__':
    main()
