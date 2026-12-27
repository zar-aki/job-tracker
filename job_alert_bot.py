#!/usr/bin/env python3
"""Point d'entrée (cron, setup.sh) : voir pipeline/daily.py."""
from pipeline.daily import run

if __name__ == "__main__":
    run()
