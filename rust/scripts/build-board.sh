#!/bin/sh
# Build the board (the same React board the Python service serves) into
#   src/rubban/service/static at the repository root, where make-app.sh and debug builds look.
set -eu
cd "$(dirname "$0")/../../board"
npm ci --no-audit --no-fund
npm run build
