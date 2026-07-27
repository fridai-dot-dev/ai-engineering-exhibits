#!/usr/bin/env bash
# Sanitization gate: no client names, codenames, concept strings, secrets, or
# personal data may appear anywhere in this repo. Exit 1 and print matches.
set -u

# Client names, internal codenames, product concepts, credentials.
PATTERNS='akoako|shair|easygate|eton|kirpa|themefinder|option training|option education|Global Research|Patrick|bartholomew\.lind|vita\.datasolutions|AIza[0-9A-Za-z_-]{10}|sk-[A-Za-z0-9]{20}|tfstate|NZD'

# Employer and vendor names attached to the source data behind exhibits 14-15.
PATTERNS="$PATTERNS"'|institute of data|dialpad'

# Personal data. Exhibit 14 derives from a corpus of real customer calls; these
# are the shapes that corpus leaks in. NZ/AU numbers in international and
# trunk-prefixed form, plus any email address.
PATTERNS="$PATTERNS"'|\+?6[14][0-9]{8,10}|\b0[24][0-9]{7,9}\b|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'

MATCHES=$(grep -riE "$PATTERNS" --exclude-dir=.git --exclude=scan.sh . || true)

# Notebooks carry stored outputs — rendered dataframes, plots, printed samples —
# which is where real data hides in plain sight. Exhibits ship as source files.
NOTEBOOKS=$(find . -name '*.ipynb' -not -path './.git/*' || true)

FAILED=0
if [ -n "$MATCHES" ]; then
  echo "SANITIZATION FAILURES:"
  echo "$MATCHES"
  FAILED=1
fi
if [ -n "$NOTEBOOKS" ]; then
  echo "NOTEBOOKS FOUND (stored outputs may contain real data):"
  echo "$NOTEBOOKS"
  FAILED=1
fi
[ "$FAILED" -eq 1 ] && exit 1

echo "clean"
