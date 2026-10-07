#!/usr/bin/env bash
# Sanitization gate: no client names, codenames, concept strings, secrets, or
# personal data may appear anywhere in this repo. Exit 1 and print matches.
set -u

# Exhibit 20 is rebuilt on synthetic data and names its vendors on purpose.
# It is exempt from the OUTSIDE_REBUILD patterns only, and in exchange must
# pass the two positive checks further down. Every other pattern applies to it.
REBUILD_DIR='20-n8n-admissions-automation'

# Client names, internal codenames, product concepts, credentials.
PATTERNS='akoako|shair|easygate|eton|kirpa|themefinder|option training|option education|Global Research|Patrick|bartholomew\.lind|vita\.datasolutions|AIza[0-9A-Za-z_-]{10}|sk-[A-Za-z0-9]{20}|tfstate|NZD'

# Employer name attached to the source data behind exhibits 14-15.
PATTERNS="$PATTERNS"'|institute of data'

# Personal data. Exhibit 14 derives from a corpus of real customer calls; these
# are the shapes that corpus leaks in. NZ/AU numbers in international and
# trunk-prefixed form.
PATTERNS="$PATTERNS"'|\+?6[14][0-9]{8,10}|\b0[24][0-9]{7,9}\b'

# Vendor name attached to that same source data, plus any email address.
# Waived inside the rebuild, which is checked more strictly below.
OUTSIDE_REBUILD='dialpad|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'

# Screenshots cannot be scanned as text. They are rendered from the same
# synthetic data as the files beside them and are checked by eye.
MATCHES=$(grep -riE "$PATTERNS" --exclude-dir=.git --exclude=scan.sh --exclude='*.png' . || true)
OUTSIDE_MATCHES=$(grep -riE "$OUTSIDE_REBUILD" --exclude-dir=.git --exclude-dir="$REBUILD_DIR" --exclude=scan.sh --exclude='*.png' . || true)

# Inside the rebuild every address must sit on a reserved example domain and
# every phone number in the range reserved for fiction (+1 xxx 555 01xx).
BAD_EMAILS=''
BAD_PHONES=''
if [ -d "$REBUILD_DIR" ]; then
  BAD_EMAILS=$(grep -rhoE --exclude='*.png' '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' "$REBUILD_DIR" | grep -viE '@example\.(com|org|net)$' | sort -u || true)
  BAD_PHONES=$(grep -rhoE --exclude='*.png' '\+[0-9][0-9 ().-]{6,18}[0-9]' "$REBUILD_DIR" | tr -d ' ().-' | grep -vE '^\+1[0-9]{3}55501[0-9]{2}$' | sort -u || true)
fi

# Notebooks carry stored outputs — rendered dataframes, plots, printed samples —
# which is where real data hides in plain sight. Exhibits ship as source files.
NOTEBOOKS=$(find . -name '*.ipynb' -not -path './.git/*' || true)

FAILED=0
if [ -n "$MATCHES$OUTSIDE_MATCHES" ]; then
  echo "SANITIZATION FAILURES:"
  [ -n "$MATCHES" ] && echo "$MATCHES"
  [ -n "$OUTSIDE_MATCHES" ] && echo "$OUTSIDE_MATCHES"
  FAILED=1
fi
if [ -n "$BAD_EMAILS" ]; then
  echo "ADDRESSES IN $REBUILD_DIR NOT ON AN EXAMPLE DOMAIN:"
  echo "$BAD_EMAILS"
  FAILED=1
fi
if [ -n "$BAD_PHONES" ]; then
  echo "PHONE NUMBERS IN $REBUILD_DIR OUTSIDE THE RESERVED 555-01xx RANGE:"
  echo "$BAD_PHONES"
  FAILED=1
fi
if [ -n "$NOTEBOOKS" ]; then
  echo "NOTEBOOKS FOUND (stored outputs may contain real data):"
  echo "$NOTEBOOKS"
  FAILED=1
fi
[ "$FAILED" -eq 1 ] && exit 1

echo "clean"
