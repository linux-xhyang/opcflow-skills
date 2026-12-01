#!/usr/bin/env python3
"""Resolve the caller's live Herdr terminal; independent of agent CLI/native thread IDs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts'))
from agent_launcher import core_terminal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--terminal', help='known current Core terminal, otherwise HC_TERMINAL_ID/hc context')
    args = parser.parse_args(argv)
    try:
        terminal = core_terminal(args.terminal)
        print(json.dumps({'address': terminal['address'], 'created_ms': terminal.get('created_ms'),
                          'cwd': terminal.get('cwd'), 'evidence': 'Herdr Core terminal context'}))
        return 0
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
