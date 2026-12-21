#!/usr/bin/env bash
# Install Docker Engine, Buildx, and Compose from Docker's official Debian repo.
set -Eeuo pipefail

log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

(( EUID == 0 )) || die 'Run as root: sudo bash debian12-docker-init.sh'
. /etc/os-release
[[ $ID == debian && ${VERSION_ID:-} == 12 ]] || die "Debian 12 is required. Found ${PRETTY_NAME:-$ID}."
arch=$(dpkg --print-architecture)
[[ $arch == amd64 || $arch == arm64 ]] || die "Unsupported architecture: $arch"
[[ -d /run/systemd/system ]] || die 'A running systemd system is required.'

# Do not silently replace a distro-managed container runtime on an existing host.
for package in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do
    if [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true) == installed ]]; then
        die "Conflicting package $package is installed. Review its workloads before replacing it with Docker CE."
    fi
done

repo=https://download.docker.com/linux/debian
list_file=/etc/apt/sources.list.d/docker.list
sources_file=/etc/apt/sources.list.d/docker.sources
if [[ -e $list_file && -e $sources_file ]]; then
    die "Both $list_file and $sources_file exist; keep one Docker apt source."
elif [[ -e $list_file ]]; then
    grep -Eq '^[[:space:]]*deb[[:space:]]+(\[[^]]*\][[:space:]]+)?https://download\.docker\.com/linux/debian/?[[:space:]]+bookworm[[:space:]]+stable([[:space:]]|$)' "$list_file" ||
        die "Expected Docker's Debian 12 stable repository in $list_file"
elif [[ -e $sources_file ]]; then
    if ! grep -Eq '^URIs:[[:space:]]+https://download\.docker\.com/linux/debian/?[[:space:]]*$' "$sources_file" ||
       ! grep -Eq '^Suites:[[:space:]]+bookworm[[:space:]]*$' "$sources_file" ||
       ! grep -Eq '^Components:[[:space:]]+stable([[:space:]]|$)' "$sources_file"; then
        die "Expected Docker's Debian 12 stable repository in $sources_file"
    fi
fi

export DEBIAN_FRONTEND=noninteractive
log 'Installing apt prerequisites'
apt-get -o Acquire::Retries=3 update
apt-get install -y --no-remove --no-install-recommends ca-certificates curl

if [[ -e $list_file ]]; then
    log "Using existing Docker apt source: $list_file"
elif [[ -e $sources_file ]]; then
    log "Using existing Docker apt source: $sources_file"
else
    log 'Adding Docker official signed apt source'
    install -d -m 0755 /etc/apt/keyrings
    key_tmp=$(mktemp /tmp/docker-key.XXXXXXXX)
    trap 'rm -f -- "$key_tmp"' EXIT
    curl -fsSL --http1.1 --proto '=https' --retry 3 --retry-all-errors --connect-timeout 15 \
        "$repo/gpg" -o "$key_tmp"
    grep -Fxq -- '-----BEGIN PGP PUBLIC KEY BLOCK-----' "$key_tmp" || die 'Invalid Docker signing key download.'
    install -m 0644 "$key_tmp" /etc/apt/keyrings/docker.asc
    cat > "$sources_file" <<EOF
Types: deb
URIs: $repo
Suites: bookworm
Components: stable
Architectures: $arch
Signed-By: /etc/apt/keyrings/docker.asc
EOF
    chmod 0644 "$sources_file"
    apt-get -o Acquire::Retries=3 update
fi

log 'Installing Docker Engine, Buildx, and Compose'
apt-get install -y --no-remove --no-install-recommends \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now containerd.service docker.service
for unit in containerd.service docker.service; do
    systemctl is-active --quiet "$unit" || die "$unit is not active."
    systemctl is-enabled --quiet "$unit" || die "$unit is not enabled at boot."
done
docker info >/dev/null || die 'Docker daemon is unavailable.'
docker compose version >/dev/null || die 'Docker Compose plugin is unavailable.'
docker buildx version >/dev/null || die 'Docker Buildx plugin is unavailable.'

log 'Docker installation complete'
docker --version
docker compose version
docker buildx version
