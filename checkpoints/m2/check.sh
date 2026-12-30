#!/bin/sh
# M2 energy model checkpoint entry point; see verify.sh for the replay.
exec sh "$(dirname "$0")/verify.sh" "$@"
