# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
FROM alpine:3.22
RUN apk add --no-cache openssl
COPY generate.sh /generate.sh
ENTRYPOINT ["sh", "/generate.sh"]
