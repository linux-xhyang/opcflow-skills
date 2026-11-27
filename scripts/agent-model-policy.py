#!/usr/bin/env python3
"""Repository and symlink entry point for the shared model policy tool."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_model_policy import main

if __name__ == "__main__":
    raise SystemExit(main())
