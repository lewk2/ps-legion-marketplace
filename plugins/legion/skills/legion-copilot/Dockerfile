ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS base

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS installer
ARG TOOL_VERSION
RUN set -eu; \
    apt-get update; \
    apt-get install --yes --no-install-recommends ca-certificates curl gzip tar; \
    case "$(uname -m)" in x86_64) arch=x64 ;; aarch64) arch=arm64 ;; *) exit 1 ;; esac; \
    case "${TOOL_VERSION:-latest}" in \
        latest) release=latest/download ;; \
        *) release="download/v${TOOL_VERSION}" ;; \
    esac; \
    url="https://github.com/github/copilot-cli/releases/${release}"; \
    archive="copilot-linux-${arch}.tar.gz"; \
    mkdir -p /tool/bin /download; \
    cd /download; \
    curl -fsSL "$url/$archive" -o "$archive"; \
    curl -fsSL "$url/SHA256SUMS.txt" -o SHA256SUMS.txt; \
    expected="$(awk -v name="$archive" '$2 == name || $2 == "*" name { print $1 }' SHA256SUMS.txt)"; \
    printf '%s\n' "$expected" | grep -Ex '[0-9a-f]{64}'; \
    printf '%s  %s\n' "$expected" "$archive" | sha256sum -c -; \
    tar --no-same-owner -xzf "$archive" -C /tool/bin copilot; \
    chmod 0755 /tool/bin/copilot; \
    output="$(/tool/bin/copilot --version)"; \
    line="$(printf '%s\n' "$output" | sed -n 1p)"; \
    version="${line#GitHub Copilot CLI }"; \
    version="${version%.}"; \
    test "$line" = "GitHub Copilot CLI $version."; \
    printf '%s\n' "$version" | grep -Ex '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?'; \
    test -z "${TOOL_VERSION:-}" || test "$version" = "$TOOL_VERSION"; \
    printf '%s\n' "$version" > /tool/version; \
    printf '%s\n' copilot > /tool/name

FROM base
LABEL io.legion.container.kind=tool
USER root
WORKDIR /
SHELL ["/bin/sh", "-ec"]
ENV HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN rm -rf /opt/legion-tool /usr/local/bin/copilot
COPY --from=installer /tool/bin/copilot /usr/local/bin/copilot
COPY --from=installer /tool/name /tool/version /opt/legion-tool/
