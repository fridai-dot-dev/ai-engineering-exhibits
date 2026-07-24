#!/usr/bin/env bash
# Sanitization gate: no client names, codenames, concept strings, or secrets
# may appear anywhere in this repo. Exit 1 and print matches if found.
set -u
PATTERNS='akoako|shair|easygate|eton|kirpa|themefinder|option training|option education|Global Research|Patrick|bartholomew\.lind|vita\.datasolutions|AIza[0-9A-Za-z_-]{10}|sk-[A-Za-z0-9]{20}|tfstate|NZD'
MATCHES=$(grep -riE "$PATTERNS" --exclude-dir=.git --exclude=scan.sh . || true)
if [ -n "$MATCHES" ]; then
  echo "SANITIZATION FAILURES:"
  echo "$MATCHES"
  exit 1
fi
echo "clean"
