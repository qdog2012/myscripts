#!/usr/bin/env bash
# Set up a Debian 13 Docker host with SSH, tmux, and Vim.
set -Eeuo pipefail

log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

SSH_PORT=2424
CONFIGURE_SSH_PORT=${CONFIGURE_SSH_PORT:-1}
SERVER_TIMEZONE=${SERVER_TIMEZONE:-auto}

configure_tmux() {
    local config=/etc/tmux.conf
    [[ -e $config ]] || install -m 0644 /dev/null "$config"
    if ! grep -Eq '^[[:space:]]*set(-option)?[[:space:]]+(-[[:alnum:]]+[[:space:]]+)*escape-time[[:space:]]' "$config"; then
        cat >> "$config" <<'TMUX_CONFIG'

# Wait for split OSC colour replies over SSH with tmux 3.5's 10 ms default.
%if #{m:3.5*,#{version}}
set -s escape-time 200
%endif
TMUX_CONFIG
    fi
}

configure_timezone() {
    local zone=$SERVER_TIMEZONE current provider candidate
    current=$(timedatectl show -p Timezone --value)
    if [[ $zone == keep ]]; then
        log "Keeping current time zone $current"
        return
    fi

    # Each endpoint returns an IANA zone for the source IP of the request.
    if [[ $zone == auto ]]; then
        zone=
        for provider in https://ipinfo.io/timezone https://ipapi.co/timezone/; do
            if candidate=$(curl -fsS --connect-timeout 4 --max-time 8 --max-filesize 256 \
                "$provider" 2>/dev/null); then
                candidate=${candidate%$'\r'}
                if valid_timezone "$candidate"; then
                    zone=$candidate
                    break
                fi
            fi
        done
        if [[ -z $zone ]]; then
            log "WARNING: Could not detect time zone. Keeping $current. Set SERVER_TIMEZONE to override."
            return
        fi
    fi
    valid_timezone "$zone" || die "Invalid SERVER_TIMEZONE: $zone"
    if [[ $current != "$zone" ]]; then
        timedatectl set-timezone "$zone"
        [[ $(timedatectl show -p Timezone --value) == "$zone" ]] || die "Failed to set time zone $zone."
    fi
    log "Server time zone is $zone"
}

valid_timezone() {
    [[ $1 == UTC || $1 =~ ^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)+$ ]] &&
        [[ -f /usr/share/zoneinfo/$1 ]]
}

install_acme() (
    local base=/serverdata/server_docker repo=https://github.com/acmesh-official/acme.sh.git
    local home="$base/acme" src="$base/acme-src" dir mode changes
    umask 077
    [[ -d $base ]] || mkdir -m 0755 -- "$base"
    [[ ! -L $base && -O $base ]] || die "Expected a root-owned directory at $base."

    # Other writers must not be able to rename the root-owned ACME directories.
    mode=$(stat -c %a "$base")
    if (( 8#$mode & 0022 )) && [[ ! -k $base ]]; then
        log "Setting the sticky bit on shared directory $base"
        chmod +t -- "$base"
    fi
    for dir in "$home" "$src"; do
        [[ ! -L $dir && ( ! -e $dir || ( -d $dir && -O $dir ) ) ]] ||
            die "Unsafe ACME directory: $dir"
    done
    install -d -m 0700 "$home"
    if [[ -x $home/acme.sh ]]; then
        log "Using existing acme.sh in $home"
    else
        log "Installing acme.sh in $home without cron or shell profile changes"
        if [[ -d $src/.git ]]; then
            [[ $(git -C "$src" remote get-url origin) == "$repo" ]] ||
                die "Unexpected acme.sh source repository in $src."
            changes=$(git -C "$src" status --porcelain)
            [[ -z $changes ]] || die "Local changes in $src. Review them before installing acme.sh."
        else
            GIT_TERMINAL_PROMPT=0 git clone --depth 1 "$repo" "$src"
        fi
        cd "$src"
        sh ./acme.sh --install --home "$home" --nocron --noprofile
    fi
    "$home/acme.sh" --home "$home" --version
)

disable_cloud_agents() {
    log 'Disabling Alibaba Cloud Assistant, its watchdog, and cloud monitoring when installed'
    CLOUD_AGENT_WARNINGS=()
    local agent unit
    # Stop the watchdog first so it cannot restart the main assistant service.
    for agent in AssistDaemon aliyun cloudmonitor; do
        unit="$agent.service"
        if [[ $(systemctl show -p LoadState --value "$unit") == loaded ]]; then
            if ! systemctl disable --now "$unit"; then
                CLOUD_AGENT_WARNINGS+=("$unit")
                log "WARNING: $unit refused to disable; check the provider's agent protection settings"
            elif systemctl is-enabled --quiet "$unit" || systemctl is-active --quiet "$unit"; then
                CLOUD_AGENT_WARNINGS+=("$unit")
                log "WARNING: $unit is still enabled or active"
            else
                log "$unit disabled and stopped"
            fi
        fi
    done
}

configure_swappiness() {
    # Load after cloud image defaults such as 99-apsara-sysctl.conf.
    local config=/etc/sysctl.d/99-zz-docker-host-swappiness.conf
    printf 'vm.swappiness = 10\n' > "$WORK_DIR/swappiness.conf"
    install -D -C -m 0644 "$WORK_DIR/swappiness.conf" "$config"
    sysctl -q -p "$config"
    [[ $(sysctl -n vm.swappiness) == 10 ]] || die 'Failed to set vm.swappiness to 10.'
    log 'Set vm.swappiness to 10 immediately and at boot'
}

configure_swap() (
    local file=/swapfile fstab=/etc/fstab ram_kib bytes active_kib work
    ram_kib=$(awk '$1 == "MemTotal:" {print $2}' /proc/meminfo)
    [[ $ram_kib =~ ^[1-9][0-9]*$ ]] || die 'Cannot determine total RAM.'
    # Linux reserves the first page for the swap header.
    bytes=$((ram_kib * 1024 + $(getconf PAGESIZE)))
    active_kib=$(awk -v file="$file" '$1 == file {print $3}' /proc/swaps)
    log "Setting usable swap on $file to $ram_kib KiB to match RAM"

    [[ ! -L $file ]] || die "Refusing to follow a symlink at $file."
    if [[ -e $file ]]; then
        [[ -f $file && $(stat -c '%u:%h' "$file") == "$EUID:1" ]] ||
            die "Expected a root-owned regular file without hard links at $file."
        [[ -n $active_kib || $(blkid -p -s TYPE -o value "$file") == swap ]] ||
            die "Refusing to replace a non-swap file at $file."
        chmod 0600 "$file"
    fi

    # Stage on the same filesystem. Keep the previous swap until its replacement works.
    work=$(mktemp -d "$file.init.XXXXXXXX")
    trap 'rm -f -- "$work/new" "$work/fstab"; rmdir "$work"' EXIT
    cp -p "$fstab" "$work/fstab"
    awk -v file="$file" '
        $1 == file {
            if ($3 != "swap") exit 1
            if (seen++) next
            if ($4 ~ /(^|,)noauto(,|$)/) sub(/noauto/, "auto", $4)
        }
        { print }
        END { if (!seen) print file, "none swap sw 0 0" }
    ' "$fstab" > "$work/fstab" || die "Conflicting $file entry in $fstab."

    if [[ ! -e $file || $(stat -c %s "$file") != "$bytes" ]]; then
        local available used_kib
        available=$(df -B1 --output=avail "$work" | tail -1)
        (( available > bytes )) || die "Insufficient free space to allocate $bytes bytes for $file."
        install -m 0600 /dev/null "$work/new"
        fallocate -l "$bytes" "$work/new" ||
            dd if=/dev/zero of="$work/new" bs=1M count="${bytes}B" status=none
        mkswap "$work/new"
        if [[ -n $active_kib ]]; then
            used_kib=$(awk -v file="$file" '$1 == file {print $4}' /proc/swaps)
            available=$(awk '$1 == "MemAvailable:" {print $2}' /proc/meminfo)
            (( used_kib < available )) || die "Insufficient available RAM to resize the active $file."
            swapoff "$file"
        fi
        if [[ -e $file ]] && ! mv -- "$file" "$work/old"; then
            if [[ -n $active_kib ]]; then swapon "$file"; fi
            die "Could not move the old $file."
        fi
        if ! mv -- "$work/new" "$file" || ! swapon "$file"; then
            if [[ -e $work/old ]]; then
                mv -- "$work/old" "$file"
                if [[ -n $active_kib ]]; then swapon "$file"; fi
            else
                rm -f -- "$file"
            fi
            die "Could not activate the new $file."
        fi
        rm -f -- "$work/old"
    elif [[ -z $active_kib ]]; then
        swapon "$file"
    fi
    awk -v file="$file" -v size="$ram_kib" '
        $1 == file && $3 == size { ok=1 } END { exit !ok }
    ' /proc/swaps || die "Active swap on $file does not match RAM."
    if ! cmp -s "$fstab" "$work/fstab"; then
        mv -- "$work/fstab" "$fstab"
    fi
    systemctl daemon-reload
    log "$file is active and configured at boot ($ram_kib KiB usable)"
)

# Keep the SSH migration in sync with the other standalone installers.
rewrite_ssh_port() {
    python3 - "$@" <<'SSH_CONFIG_PYTHON'
import glob
import json
from pathlib import Path
import re
import shlex
import shutil
import sys

mode, main, backup, port = sys.argv[1:]
include_base = Path(main).absolute().parent
main, backup = Path(main).resolve(), Path(backup)
manifest = backup / 'manifest.json'
if mode == 'restore':
    if manifest.exists():
        for item in json.loads(manifest.read_text()):
            shutil.copyfile(backup / item['backup'], item['path'])
    raise SystemExit(0)

files = {}
directive = re.compile(r'^\s*([A-Za-z]+)(?:\s*=\s*|\s+)(.*?)\s*$')
marker = '# debian13-init SSH port\n'


def read_config(path):
    path = path.resolve()
    if path in files:
        return
    text = path.read_text()
    files[path] = text
    for line in text.splitlines():
        match = directive.match(line)
        if match and match[1].lower() == 'match':
            criteria = shlex.split(match[2], comments=True)
            for index in range(0, len(criteria), 2):
                if criteria[index].lower() == 'localport' and criteria[index + 1] != port:
                    raise SystemExit(
                        f'{path}: Match LocalPort policy needs manual migration '
                        f'before switching SSH to {port}; SSH configs were not changed.')
        if match and match[1].lower() == 'include':
            for pattern in shlex.split(match[2], comments=True):
                pattern = Path(pattern)
                if not pattern.is_absolute():
                    pattern = include_base / pattern
                for included in sorted(glob.glob(str(pattern))):
                    read_config(Path(included))


read_config(main)
changes = {}
for path, original in files.items():
    text = original
    if path == main and text.startswith(marker):
        # Remove only our port line and separator. Debian's file can start with a blank line.
        text = re.sub(r'^Port [0-9]+\n\n?', '', text[len(marker):], count=1)
    lines = []
    for line in text.splitlines(keepends=True):
        match = directive.match(line)
        key = match[1].lower() if match else ''
        if key == 'port':
            line = '# debian13-init disabled old port: ' + line.lstrip()
        elif key == 'listenaddress':
            tokens = shlex.split(match[2], comments=True)
            address = tokens[0]
            if re.fullmatch(r'\[[^\]]+\]:[0-9]+', address) or re.fullmatch(r'[^:]+:[0-9]+', address):
                tokens[0] = address.rsplit(':', 1)[0] + ':' + port
                line = 'ListenAddress ' + ' '.join(tokens) + '\n'
        lines.append(line)
    updated = ''.join(lines)
    if path == main:
        updated = marker + 'Port ' + port + '\n\n' + updated
    if updated != original:
        changes[path] = updated

# Prepare every backup before writing any config, including files outside the
# usual config.d directory that are reached through Include directives.
backup.mkdir(parents=True, mode=0o700, exist_ok=True)
records = []
for index, path in enumerate(changes):
    name = f'{index}.conf'
    shutil.copy2(path, backup / name)
    records.append({'path': str(path), 'backup': name})
manifest.write_text(json.dumps(records, indent=2) + '\n')
for path, updated in changes.items():
    path.write_text(updated)
SSH_CONFIG_PYTHON
}

configure_ssh_port() {
    local config=/etc/ssh/sshd_config backup ready=0 ssh_pid
    local service_active=0 service_enabled=0 socket_active=0 socket_enabled=0 socket_loaded=0
    log "Configuring SSH on TCP $SSH_PORT; allow this port in the cloud security group and local firewall"
    install -d -m 755 /run/sshd
    /usr/sbin/sshd -t || die 'Existing SSH config is invalid; correct it before changing the port.'
    [[ -n $WORK_DIR ]] || WORK_DIR=$(mktemp -d /tmp/debian13-init.XXXXXXXX)
    backup="/root/.config/debian13-init/ssh-backup-$(date +%Y%m%d-%H%M%S)-$$"
    install -d -m 700 "$backup"
    if systemctl is-active --quiet ssh.service; then service_active=1; fi
    if systemctl is-enabled --quiet ssh.service; then service_enabled=1; fi
    if [[ $(systemctl show -p LoadState --value ssh.socket) == loaded ]]; then
        socket_loaded=1
        if systemctl is-active --quiet ssh.socket; then socket_active=1; fi
        if systemctl is-enabled --quiet ssh.socket; then socket_enabled=1; fi
    fi
    if [[ $socket_active == 1 && $service_active == 1 ]]; then
        [[ $(systemctl show -p KillMode --value ssh.service) == process ]] ||
            die 'Socket-activated SSH migration requires ssh.service KillMode=process to preserve current sessions.'
    fi
    if rewrite_ssh_port configure "$config" "$backup" "$SSH_PORT" &&
       /usr/sbin/sshd -t && /usr/sbin/sshd -T > "$WORK_DIR/ssh-effective.conf" &&
       awk -v port="$SSH_PORT" '
           $1 == "port" { found=1; if ($2 != port) bad=1 }
           $1 == "listenaddress" && $2 !~ (":" port "$") { bad=1 }
           END { exit (!found || bad) }
       ' "$WORK_DIR/ssh-effective.conf" &&
       { [[ $socket_loaded == 0 ]] || systemctl disable --now ssh.socket; } &&
       systemctl enable ssh.service &&
       { if [[ $service_active == 1 && $socket_active == 0 ]]; then
             systemctl reload ssh.service
         elif [[ $service_active == 1 ]]; then
             # Drop inherited socket FDs; Debian's KillMode=process leaves all
             # established SSH session processes running during this restart.
             systemctl restart ssh.service
         else
             systemctl start ssh.service
         fi; }; then
        for _ in {1..15}; do
            ssh_pid=$(systemctl show -p MainPID --value ssh.service)
            if systemctl is-active --quiet ssh.service &&
               systemctl is-enabled --quiet ssh.service &&
               ss -ltnpH | awk -v pid="$ssh_pid" -v port="$SSH_PORT" '
                   $0 ~ ("pid=" pid ",") { found=1; if ($4 !~ (":" port "$")) bad=1 }
                   END { exit (!found || bad) }
               '; then
                ready=1
                break
            fi
            sleep 1
        done
    fi
    if [[ $ready != 1 ]]; then
        log 'SSH port change failed; restoring the previous configuration'
        rewrite_ssh_port restore "$config" "$backup" "$SSH_PORT"
        if /usr/sbin/sshd -t; then
            if [[ $socket_active == 1 ]]; then
                systemctl stop ssh.service || true
                systemctl start ssh.socket || true
                if [[ $service_active == 1 ]]; then systemctl start ssh.service || true; fi
            elif [[ $service_active == 1 ]]; then
                systemctl reload ssh.service || systemctl start ssh.service || true
            else
                systemctl stop ssh.service || true
            fi
        fi
        if [[ $service_enabled == 0 ]]; then systemctl disable ssh.service || true; fi
        if [[ $socket_enabled == 1 ]]; then systemctl enable ssh.socket || true; fi
        journalctl -u ssh.service -n 20 --no-pager >&2
        die "SSH port change failed; backups are at $backup. Check /etc/default/ssh and systemd overrides for command-line port settings."
    fi
    log "SSH is listening on TCP $SSH_PORT and enabled at boot; current SSH sessions remain connected"
    log "SSH config backups: $backup"
}

(( EUID == 0 )) || die 'Run as root: sudo bash debian13-docker-init.sh'
[[ $CONFIGURE_SSH_PORT == 0 || $CONFIGURE_SSH_PORT == 1 ]] || die 'CONFIGURE_SSH_PORT must be 0 or 1.'
. /etc/os-release
[[ $ID == debian && ${VERSION_ID:-} == 13 ]] || die "Debian 13 is required. Found ${PRETTY_NAME:-$ID}."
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
    grep -Eq '^[[:space:]]*deb[[:space:]]+(\[[^]]*\][[:space:]]+)?https://download\.docker\.com/linux/debian/?[[:space:]]+trixie[[:space:]]+stable([[:space:]]|$)' "$list_file" ||
        die "Expected Docker's Debian 13 stable repository in $list_file"
elif [[ -e $sources_file ]]; then
    if ! grep -Eq '^URIs:[[:space:]]+https://download\.docker\.com/linux/debian/?[[:space:]]*$' "$sources_file" ||
       ! grep -Eq '^Suites:[[:space:]]+trixie[[:space:]]*$' "$sources_file" ||
       ! grep -Eq '^Components:[[:space:]]+stable([[:space:]]|$)' "$sources_file"; then
        die "Expected Docker's Debian 13 stable repository in $sources_file"
    fi
fi

export DEBIAN_FRONTEND=noninteractive
WORK_DIR=$(mktemp -d /tmp/debian13-docker.XXXXXXXX)
trap 'rm -rf -- "$WORK_DIR"' EXIT

log 'Installing prerequisites and server utilities'
apt-get -o Acquire::Retries=3 update
apt-get install -y --no-remove --no-install-recommends \
    ca-certificates curl git openssl tmux vim openssh-server iproute2 python3 util-linux procps tzdata

configure_tmux
configure_timezone
configure_swap
configure_swappiness

# Preserve existing data, ownership, and permissions on reruns.
for dir in /serverdata /serverdata/mysql /serverdata/wwwroot; do
    [[ -d $dir ]] || mkdir -m 0755 -- "$dir"
done

if ! grep -Eq '^[[:space:]]*alias[[:space:]]+ll=' /etc/bash.bashrc; then
    cat >> /etc/bash.bashrc <<'ALIASES'

alias ll='ls $LS_OPTIONS -l'
ALIASES
fi

# Vim can load defaults.vim after the system vimrc and turn the mouse back on.
[[ -e /etc/vim/vimrc.local ]] || install -m 0644 /dev/null /etc/vim/vimrc.local
if ! grep -Fqx 'augroup Debian13InitMouse' /etc/vim/vimrc.local 2>/dev/null; then
    cat >> /etc/vim/vimrc.local <<'VIM_MOUSE'

" Disable mouse mode by default, including after defaults.vim runs.
set mouse=
augroup Debian13InitMouse
  autocmd!
  autocmd VimEnter * if empty($MYVIMRC) && empty($VIMINIT) && empty($EXINIT) | set mouse= | endif
augroup END
VIM_MOUSE
fi

if [[ $CONFIGURE_SSH_PORT == 1 ]]; then
    configure_ssh_port
else
    log 'Leaving SSH ports unchanged (CONFIGURE_SSH_PORT=0)'
fi

disable_cloud_agents

if [[ -e $list_file ]]; then
    log "Using existing Docker apt source: $list_file"
elif [[ -e $sources_file ]]; then
    log "Using existing Docker apt source: $sources_file"
else
    log 'Adding Docker official signed apt source'
    install -d -m 0755 /etc/apt/keyrings
    key_tmp="$WORK_DIR/docker.asc"
    curl -fsSL --http1.1 --proto '=https' --retry 3 --retry-all-errors --connect-timeout 15 \
        "$repo/gpg" -o "$key_tmp"
    grep -Fxq -- '-----BEGIN PGP PUBLIC KEY BLOCK-----' "$key_tmp" || die 'Invalid Docker signing key download.'
    install -m 0644 "$key_tmp" /etc/apt/keyrings/docker.asc
    cat > "$sources_file" <<EOF
Types: deb
URIs: $repo
Suites: trixie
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

install_acme

log 'Docker installation complete'
docker --version
docker compose version
docker buildx version
if ((${#CLOUD_AGENT_WARNINGS[@]})); then
    printf 'Cloud agents requiring manual disable: %s\n' "${CLOUD_AGENT_WARNINGS[*]}"
fi
