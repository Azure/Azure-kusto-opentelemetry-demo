#!/bin/sh
# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
set -eu
umask 077

if [ -s /checkoutservice/server.key ] && [ -s /paymentservice/server.key ] &&
    openssl verify -CAfile /public/ca.crt /checkoutservice/server.crt /paymentservice/server.crt; then
    exit 0
fi

# Keep the signing key out of the shared volumes.
work=$(mktemp -d)
trap 'rm -f "$work/ca.key" "$work/server.csr" "$work/extensions"; rmdir "$work"' EXIT
openssl req -x509 -newkey rsa:3072 -nodes -days 366 -sha256 \
    -subj "/CN=Demo gRPC CA" -addext "basicConstraints=critical,CA:TRUE" \
    -keyout "$work/ca.key" -out /public/ca.crt
chmod 644 /public/ca.crt

for service in checkoutservice paymentservice; do
    openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$service" \
        -keyout "/$service/server.key" -out "$work/server.csr"
    printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$service" > "$work/extensions"
    openssl x509 -req -in "$work/server.csr" -CA /public/ca.crt -CAkey "$work/ca.key" \
        -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 \
        -extfile "$work/extensions" -out "/$service/server.crt"
done
chown 1000:1000 /paymentservice/server.key /paymentservice/server.crt
