FROM alpine:3.20

# Alpine community no longer ships the etcd package. The upstream release
# binary is static and runs on musl.
ARG ETCD_VERSION=v3.5.17
ARG TARGETARCH

RUN set -eu \
 && apk add --no-cache ca-certificates wget \
 && arch="${TARGETARCH:-}" \
 && if [ -z "$arch" ]; then \
      case "$(uname -m)" in \
        x86_64) arch=amd64 ;; \
        aarch64|arm64) arch=arm64 ;; \
        *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;; \
      esac; \
    fi \
 && case "$arch" in \
      amd64|arm64) ;; \
      *) echo "unsupported architecture: $arch" >&2; exit 1 ;; \
    esac \
 && wget -q -O /tmp/etcd.tar.gz \
      "https://github.com/etcd-io/etcd/releases/download/${ETCD_VERSION}/etcd-${ETCD_VERSION}-linux-${arch}.tar.gz" \
 && tar -xzf /tmp/etcd.tar.gz -C /tmp \
 && install -m 0755 "/tmp/etcd-${ETCD_VERSION}-linux-${arch}/etcd" /usr/local/bin/etcd \
 && install -m 0755 "/tmp/etcd-${ETCD_VERSION}-linux-${arch}/etcdctl" /usr/local/bin/etcdctl \
 && rm -rf /tmp/etcd.tar.gz "/tmp/etcd-${ETCD_VERSION}-linux-${arch}" \
 && etcd --version \
 && wget --version >/dev/null
