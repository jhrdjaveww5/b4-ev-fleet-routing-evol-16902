#!/bin/sh
# M4 bay locking and V2 dispatch checkpoint entry point; see verify.sh for the replay.
exec sh "$(dirname "$0")/verify.sh" "$@"
