# Debian server setup

For a Docker host with basic server tools, use the installer for
[Debian 13](#debian-13-docker-installation) or [Debian 12](#debian-12-docker-installation).

## Debian 12 full setup

`debian12-llm-init.sh` installs 1Panel, Docker with Compose, OpenResty through the
1Panel app store, Trojan with TLS, the FRP client, a small XFCE desktop, Google
Chrome, and TigerVNC on a fresh Debian 12 amd64 server. It also installs Node.js `v24.21.0`, `tmux`, `htop`,
and `vim`. It disables mouse mode by default in `vi` and `vim` and adds
interactive Bash aliases for `ll`, `cp -i`, and `mv -i`. Run it as root:

```bash
curl -fsSLO https://raw.githubusercontent.com/qdog2012/myscripts/main/debian12-llm-init.sh
bash debian12-llm-init.sh
```

Before changing the system, the script asks whether to install 1Panel and
prompts for the Trojan domain, FRP server IPv4 address, authentication token,
and local server prefix. It then configures public DNS and completes base
utilities, Node.js, time zone/date settings, XFCE, TigerVNC, and Chrome.
After verifying VNC is listening on
`127.0.0.1:5901`, it configures Trojan and frpc, then installs the
selected 1Panel stack as the final stage. If a later stage fails, the
configured desktop and VNC service remain available.

Answer `n` to skip 1Panel, Docker, Compose, and OpenResty together. Press Enter
to accept the default installation. Set `INSTALL_1PANEL=0` or
`INSTALL_1PANEL=1` to supply the choice without a prompt. Without a terminal
or an explicit choice, the script defaults to installing 1Panel.

```bash
INSTALL_1PANEL=0 bash debian12-llm-init.sh
```

The server prefix sets the persistent hostname to `<prefix>-server`. For
example, `us3` sets the hostname to `us3-server` and the FRP proxy prefix to
`us3`. The prefix is converted to lowercase. Use 1–56 letters, digits, or
hyphens, with a letter or digit at each end. Set `SERVER_PREFIX=us3` to supply
the value without a prompt, including when `INSTALL_FRPC=0`. Where cloud-init
is installed, the script configures it to preserve the new hostname.

The script installs OpenSSH Server and changes its listening port to **2424**
after the base packages are ready. Allow inbound TCP `2424` in the cloud
security group and any local firewall **before running the script**. It does
not change authentication settings or automatically edit firewall rules.
After setup, connect with:

```bash
ssh -p 2424 root@YOUR_SERVER
```

The SSH step updates global `Port` directives in the main config and its
included files, as well as explicit ports in `ListenAddress`. Modified files
are backed up under `/root/.config/debian12-init/ssh-backup-*`, with a manifest
mapping each backup to its original path. A `Match LocalPort` rule targeting
other ports stops the change before SSH configs are modified; migrate such
port-dependent login rules manually first. It checks syntax and effective
listening addresses before applying the change. It enables `ssh.service` at
boot and disables `ssh.socket` so the socket unit cannot keep port `22` open.
Ordinary daemon mode uses a reload; socket-activated mode restarts the listener
with Debian's `KillMode=process`, preserving established SSH sessions. If the
service fails to listen on `2424`, it restores the previous configuration and
service/socket state. The local listener check cannot verify cloud firewall
access; keep the current session open until a new connection on `2424` works.

Before the first network installation, the script configures public DNS as
`1.1.1.1` and `8.8.8.8`. It uses systemd-resolved with the global `~.` route
and links `/etc/resolv.conf` to its local stub. More specific per-link routes,
including Tailscale's private domains, keep their own DNS servers. On minimal
images without systemd-resolved, a temporary public resolver configuration
allows apt to install it before switching to the stub. The original
`/etc/resolv.conf` is backed up once at `/etc/resolv.conf.debian12-init.bak`.
DNS resolution is checked before installation continues; the resolver is
enabled at boot.

Node.js is downloaded from the official `node-v24.21.0-linux-x64.tar.xz`
release, verified against its SHA-256 checksum, and installed at
`/serverdata/node`. The script adds `export PATH="/serverdata/node/bin:$PATH"`
to `/etc/bash.bashrc` for new interactive Bash terminals and sets PATH for its
own process. An existing installation of the same version is reused, preserving
global npm packages. A different installation is backed up before replacement;
its global packages remain in that backup and are not migrated automatically.

If present, the script stops and disables the Alibaba Cloud Assistant watchdog
`AssistDaemon.service` first, then its main `aliyun.service`, and
`cloudmonitor.service`. Stopping the watchdog first prevents it from restarting
the assistant. This disables cloud-console command execution, remote assistance,
and cloud monitoring provided by these agents. Aegis is left to manual
management through the Alibaba Cloud console.
If an agent refuses to disable, the script reports it for manual action and
continues the rest of the setup.

The script prints the 1Panel URL (`/admin`), 1Panel account/password, and desktop
user when installation completes. It saves the generated panel password in
`/root/.config/debian12-init/credentials` with mode `0600` for a rerun. The
default 1Panel port is `8080` and its account is `admin`; set `PANEL_PORT` to
choose another port. The default desktop user is `desktop`; set `DESKTOP_USER`
to change it. When installing 1Panel, Docker and OpenResty are installed by
default. Set `INSTALL_DOCKER=0` to skip both, or `INSTALL_OPENRESTY=0` to keep
Docker without OpenResty. On a rerun of a matching 1Panel installation, the script also
installs Docker and OpenResty if they are missing. New 1Panel installations live in
`/serverdata/1panel`. OpenResty appears under 1Panel's installed apps, with
HTTP on `80` and HTTPS on `18443`. The script places
`tls-forward-443.conf` in `/serverdata/1panel/www/stream.d`, mounts that
directory into OpenResty, and loads it in a `stream` block. Its TLS stream
listener binds to every IPv4 interface on port `443`; allow inbound TCP `443`
in the cloud security group for public access. Unknown SNI names forward to
`127.0.0.1:18443`. Docker and the OpenResty container start automatically
after a reboot.
Rerunning the script preserves custom SNI mappings in the installed stream
configuration while upgrading an old loopback-only 443 listener to public IPv4.
The default OpenResty HTTPS site has no certificate; configure a site and
certificate in 1Panel before expecting direct HTTPS requests to succeed.

Before installing OpenResty, the script waits up to 120 seconds for 1Panel's
local HTTP entrance to respond. A running systemd process can still be starting
its HTTP listener. Local API requests bypass HTTP proxy environment variables.
If startup times out, the script reports the endpoint and service/log commands
to check. After resolving the panel issue, download the script again and rerun
it; saved panel credentials and existing OpenResty installations are reused.

An existing 1Panel installation at another base directory must be migrated
before rerunning this script; the script does not move its application data.

TigerVNC has no password and listens only on `127.0.0.1:5901`. From your own
computer, create an SSH tunnel and then connect a VNC viewer to
`127.0.0.1:5901`:

```bash
ssh -p 2424 -L 5901:127.0.0.1:5901 root@YOUR_SERVER
```

The printed tunnel commands use `2424`, even when the current session was
opened on the old port. Set `SSH_TUNNEL_PORT` only if an external NAT mapping
uses a different public port; this affects examples, not the SSH service.

The XFCE desktop UI defaults to English (`LANG=en_US.UTF-8`,
`LANGUAGE=en_US:en`, `LC_MESSAGES=en_US.UTF-8`). The lightweight WenQuanYi Micro
Hei font supports Chinese text in XFCE and Chrome.
`LC_ALL` is cleared so it cannot override the UI language or regional dates.
Its default resolution is `1680x1050`; set
`VNC_GEOMETRY=WIDTHxHEIGHT` before running to change it. The 1Panel and VNC
systemd services are enabled at boot.

If the cloud firewall blocks direct access to the 1Panel port, use a tunnel:

```bash
ssh -p 2424 -L 8080:127.0.0.1:8080 root@YOUR_SERVER
```

Then open `http://127.0.0.1:8080/admin`. To use the public 1Panel URL,
allow inbound TCP `8080` in the cloud firewall or security group.

The script uses the official 1Panel `v1.10.34-lts` package and verifies its
SHA-256 checksum. It installs Chrome from Google's signed apt repository and
disables Chrome's on-device AI model through the managed
`GenAILocalFoundationalModelSettings` policy. This keeps the setting off for all
Chrome profiles and shows it as managed in Chrome settings.

The desktop Chrome launcher also sets the English locale and passes
`--lang=en-US`, including when an existing Chinese shell environment launches
it. It preserves the selected `LC_TIME` date locale. Rerunning the installer
restarts the VNC session with the English desktop settings; restart Chrome
to apply the launcher language to an existing browser process.

The script also writes `/etc/opt/chrome/policies/managed/20-low-resource.json`
with these mandatory policies for existing and future Chrome profiles:

| Setting | Policy | Value |
| --- | --- | --- |
| Memory Saver enabled | `HighEfficiencyModeEnabled` | `true` |
| Maximum memory savings | `MemorySaverModeSavings` | `2` |
| Webpage preloading disabled | `NetworkPredictionOptions` | `2` |
| Graphics acceleration disabled | `HardwareAccelerationModeEnabled` | `false` |

Settings appear as managed. Restart Chrome after applying them to an existing
installation, then open `chrome://policy` to check their status. Maximum Memory
Saver discards inactive tabs sooner and can cause more frequent reloads; it
does not cap the active tab's memory. Disabling graphics acceleration suits
this VNC setup but can increase CPU usage on graphics-heavy pages. Policy
names, values, and supported versions follow the
[Chromium policy definitions](https://github.com/chromium/chromium/tree/main/components/policy/resources/templates/policy_definitions/Miscellaneous).

For machines with less than 2 GiB RAM and no active swap, it adds a 4 GiB swap file.
It also sets `vm.swappiness=60` immediately and persistently in `/etc/sysctl.conf`,
replacing an existing value such as `0`. The original sysctl file is backed up
once at `/etc/sysctl.conf.debian12-init.bak`. Existing swap files are retained
without resizing.
The desktop Chrome launcher clears stale profile locks left by a server host-name
change when no Chrome process is running.

The system time zone is detected from the server's public IPv4 address using
IP geolocation. An unsuccessful lookup leaves the existing time zone unchanged.
Set `SERVER_TIMEZONE=Asia/Shanghai` to choose an IANA time zone explicitly, or
`SERVER_TIMEZONE=keep` to preserve the current setting.

The script also selects a date-format locale from the public IP's country. It
sets `LC_TIME` for the system and XFCE session while keeping the desktop UI in
English. It also sets the XFCE panel clock to `%x`, so its visible date follows
`LC_TIME`. The script generates the chosen date locale as needed. If geolocation
fails, it keeps the prior date locale. Set `DATE_LOCALE=en_GB.UTF-8` to override
the automatic selection, or `DATE_LOCALE=keep` to preserve the current date locale.

## Trojan for Spectre

Trojan is installed by default using Debian's `trojan` package, with a locally
generated self-signed TLS certificate on TCP `8443`. The existing OpenResty
`443` stream listener and website HTTPS port `18443` keep their current roles.
Set `TROJAN_PORT=PORT` to select another
unoccupied port (1024–65535). Set `INSTALL_TROJAN=0` to skip Trojan and its
domain prompt.

For client access, create a DNS **A record** for the chosen domain pointing to
this server's public IPv4 address. Use DNS-only mode rather than a CDN proxy.
Avoid AAAA records: this setup listens on IPv4. Allow inbound TCP `8443` (or
your chosen `TROJAN_PORT`) in the cloud security group and any local firewall.
The installer does not modify firewall rules. Certificates are generated
locally; Trojan setup does not use ACME, install Certbot, or require port `80`.

At startup, enter the domain alone, without `https://`, a port, or a path.
Invalid values are rejected before any system changes. Reruns still prompt;
press Enter to reuse the previous domain or enter a replacement. The random
48-character password is retained across reruns. The prompt reads from the
terminal even with `curl | bash`; downloading and then running the script as
shown above is recommended. Set `INSTALL_TROJAN=0` to skip this prompt in an
unattended installation.

The certificate includes the entered domain in its Subject Alternative Name
and is valid for 3650 days. Reruns reuse a matching certificate and key if more
than 30 days remain. Changing the domain, an invalid/mismatched key, or a
certificate approaching expiry triggers replacement; the old files are backed
up under `/etc/trojan/tls/backup-*`. Update any client certificate trust/pin
after replacing the certificate. There is no certificate renewal service;
rerun the installer before expiry to generate a replacement.

The installer enables `trojan.service` at boot, checks a local TLS handshake
against the generated certificate and domain, and prints the server, port,
password, and certificate SHA-256 fingerprint. The summary ends with the
`trojan://` import link and a QR code rendered by `qrencode`. Scan the code
in Spectre or copy the link to import the node. Keep TLS enabled. If the client
supports trusting or pinning this certificate, configure that. Otherwise,
enable **skip certificate verification** in Spectre. Skipping verification
encrypts traffic without authenticating the server. Check this setting after
importing from the link or QR code.
Credentials are also saved in
`/root/.config/debian12-init/trojan` with mode `0600`. An existing Trojan
installation not managed by this script must be migrated before running this
stage; it is not overwritten automatically.

The managed server config is `/etc/trojan/debian12-init.json`. The packaged
service runs as `nobody`; its `credentials.conf` systemd override supplies
private copies of the config, certificate, and private key using
`LoadCredential`. The certificate is `/etc/trojan/tls/server.crt`; the key is
`/etc/trojan/tls/server.key`, with mode `0600` inside a root-only directory.
Check the service with:

```bash
systemctl status trojan --no-pager
ss -lntp | grep ':8443'
```

If startup fails, resolve any port conflict and rerun the installer. The
desktop, VNC, and generated Trojan password remain available.

## FRP client for an existing server

The initialization script installs the checksummed Linux amd64 FRP client
`0.71.0` under `/serverdata/service/frp`. The startup prompt reads the token
without echoing it. The client uses QUIC on UDP `9997`. The existing FRP server
must accept QUIC on that port and use the token entered at startup.

The local server prefix is used for the STCP proxy names:

| Proxy name | Local destination | Visitor port |
| --- | --- | --- |
| `<name>_vnc` | `127.0.0.1:5901` | `9108` |
| `<name>_api` | `127.0.0.1:443` | `4005` |
| `<name>_https` | `127.0.0.1:18443` | `9205` |

All three STCP proxies share one randomly generated 32-character `secretKey`.
The entered token authenticates the client to the FRP server. The script stores
both values in `/serverdata/service/frp/frpc.toml` with mode `0600`. Existing
visitors that used the token as their `secretKey` need the new key when you first
apply this update. Subsequent runs reuse the generated key.

The setup summary prints three `[[visitors]]` blocks with the actual proxy names
and shared STCP key. Add these blocks to the visitor's `frpc.toml`. Each visitor
listens on `0.0.0.0` at the port shown in the table.

On a rerun, changed settings replace the generated config and the previous file
is preserved in a private `backup.*` directory next to it. `frpc.service` starts at boot and retries if
the connection to the server is unavailable. View registration and connection
errors with `journalctl -u frpc.service -n 30 --no-pager`. For the HTTPS and API
proxies to forward traffic, their local listeners need to be running.

Set `INSTALL_FRPC=0` when running the script to skip its FRP prompts and setup.

## FRP tunnel through an internal server

For a persistent FRP STCP tunnel from a separate internal Linux server to the
existing OpenResty HTTPS listener, see [frp-tunnel.md](frp-tunnel.md).
The optional `install-frp-tunnel.sh` and `install-frp-visitor.sh` installers create
systemd services, verify release checksums, and enable certificate validation.
These optional installers provide a separate FRP setup with mutual TLS.

## Debian 13 Docker installation

Run as root on Debian 13 (Trixie) with systemd on amd64 or arm64.
**Allow inbound TCP 2424** from your management network in the cloud security
group and local firewall before running the installer. It switches SSH to
2424 by default.

```bash
curl -fsSLO https://raw.githubusercontent.com/qdog2012/myscripts/main/debian13-docker-init.sh
bash debian13-docker-init.sh
```

The script uses Docker's signed Trixie repository. See the
[shared settings](#debian-docker-host-settings) for details on swap and SSH.

For tmux 3.5.x, the installer sets `escape-time` to 200 ms in `/etc/tmux.conf`
unless a timeout is already configured. This gives terminal colour replies
time to arrive in multiple packets over SSH. Pressing Escape alone can take
up to 200 ms to register. To apply the setting to an existing tmux server
without closing sessions, run `tmux set-option -s escape-time 200`.

By default, the Debian 13 installer looks up the time zone of the server's
public IP using IPinfo over HTTPS, with ipapi.co as a fallback. It applies
the result with `timedatectl`. If neither returns a valid time zone, the
installer warns and keeps the current setting. A proxy or VPN can affect
the detected location.

To skip both lookups, specify an IANA time zone or use `keep` to leave the
current time zone unchanged.

```bash
SERVER_TIMEZONE=Asia/Shanghai bash debian13-docker-init.sh
# Or keep the current time zone
SERVER_TIMEZONE=keep bash debian13-docker-init.sh
```

## Debian 12 Docker installation

Run as root on Debian 12 (Bookworm) with systemd on amd64 or arm64.
**Allow inbound TCP 2424** from your management network in the cloud security
group and local firewall first. The installer switches SSH to 2424 by default.

```bash
curl -fsSLO https://raw.githubusercontent.com/qdog2012/myscripts/main/debian12-docker-init.sh
bash debian12-docker-init.sh
```

## Debian Docker host settings

Both standalone installers use Docker's signed repository for the selected
Debian release. They install Docker Engine, the Docker CLI, containerd, Buildx,
and Compose, start Docker and containerd, enable both at boot, and check the
daemon and both plugins.

The scripts also install `tmux` and Vim, disable mouse mode by default in `vi`
and `vim`, and add `ll` as an alias for `ls $LS_OPTIONS -l` in new interactive
Bash sessions. They create `/serverdata`, `/serverdata/mysql`, and
`/serverdata/wwwroot` with mode `0755` if missing. Existing directories keep
their contents, ownership, and permissions. Docker keeps its current storage
location.

Both installers install Git and OpenSSL and make a shallow clone of the
[official acme.sh repository](https://github.com/acmesh-official/acme.sh)
in `/serverdata/server_docker/acme-src`. They install the client in
`/serverdata/server_docker/acme` with mode `0700`. If the parent directory is
group- or world-writable, they add the sticky bit to prevent other users from
renaming the root-owned ACME directories.

The `--nocron --noprofile` options leave cron and shell profiles unchanged.
Certificate issuance and renewal scheduling are separate steps. Subsequent
runs reuse the installed client and preserve its account and certificates.
To check the installed version, run this command as root.

```bash
/serverdata/server_docker/acme/acme.sh --home /serverdata/server_docker/acme --version
```

Both Docker installers stop and disable the Alibaba Cloud Assistant watchdog
(`AssistDaemon.service`), Cloud Assistant (`aliyun.service`), and CloudMonitor
(`cloudmonitor.service`) in that order when installed. This turns off remote
commands and monitoring provided by these agents. The scripts skip missing
services, report any that remain active or enabled, and leave Aegis and
`cloud-init` unchanged.

The installer enables `/swapfile` immediately and at boot through `/etc/fstab`.
Its usable capacity matches `MemTotal` in `/proc/meminfo`. The file uses one
additional memory page for the swap header and has mode `0600`. Run `free -b`
and `swapon --show --bytes` to verify the sizes.

Rerunning after a RAM change resizes the file. The replacement needs enough
free disk space for a new file while the old one is still present. The installer
leaves other swap devices unchanged. It sets the system-wide `vm.swappiness`
to `10` immediately and at boot using
`/etc/sysctl.d/99-zz-docker-host-swappiness.conf`. Run `sysctl vm.swappiness`
to check the current value.

Keep your current SSH session open until you have logged in from a second terminal.

```bash
ssh -p 2424 root@YOUR_SERVER
```

Modified SSH files are backed up under `/root/.config/debian13-init/ssh-backup-*`
or `/root/.config/debian12-init/ssh-backup-*` according to the Debian release.
The installer restores them if the local configuration or listener check
fails. These checks cannot verify an external firewall. To defer the SSH
change, prefix the Bash command with `CONFIGURE_SSH_PORT=0` and rerun
without the variable once the port is open.

Rerunning the installer can upgrade Docker packages. It checks for conflicts
with distribution packages such as `docker.io`, `containerd`, and `runc` before
making changes. If it finds a conflict, review existing workloads before
switching to Docker CE.

If Docker Hub times out, you can test image downloads and container execution
with the Docker Official Image for `hello-world` on Amazon ECR Public.
This command leaves the daemon's registry settings unchanged.

```bash
docker run --rm public.ecr.aws/docker/library/hello-world:latest
```

## Ubuntu 24.04 Docker installation

For a standalone Docker installation on Ubuntu 24.04 (amd64 or arm64), run:

```bash
sudo bash ubuntu24-install-docker.sh
```

`ubuntu24-install-docker.sh` installs Docker Engine, containerd, Buildx, and
the Compose plugin from Docker's signed apt repository. It enables Docker at
boot and verifies the daemon and plugins. It can be rerun. It stops with an
error if conflicting distro Docker/containerd packages are installed, so an
existing deployment is not replaced implicitly.
