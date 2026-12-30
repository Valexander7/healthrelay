#!/bin/bash
set -eu
cd "$(dirname "$0")"
if [ -x .venv/bin/healthrelay ]; then
  .venv/bin/healthrelay tour
else
  printf '%s\n' 'Open README.md and run the setup command first.'
fi
if [ -t 0 ]; then
  read -r -p 'Press Return to close. ' _
fi
