#!/bin/sh
set -eu

if command -v gitleaks >/dev/null 2>&1; then
    exec gitleaks dir . --redact --no-banner --exit-code 1
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "gitleaks is required (or Docker for the pinned gitleaks image)" >&2
    exit 1
fi

image='ghcr.io/gitleaks/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854'
exec docker run --rm -v "$PWD:/repo:ro" "$image" dir /repo --redact --no-banner --exit-code 1
