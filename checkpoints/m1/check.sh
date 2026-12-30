#!/bin/sh
# M1 ICE baseline checkpoint entry point; see verify.sh for the replay.
exec sh "$(dirname "$0")/verify.sh" "$@"
