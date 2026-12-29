#!/usr/bin/env python3
"""Run the public verifier from either entry point."""
from pathlib import Path
import runpy

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "reproduce.py"), run_name="__main__")
