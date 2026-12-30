#!/bin/sh
# M3 router checkpoint entry point; see verify.sh for the replay.
exec sh "$(dirname "$0")/verify.sh" "$@"
