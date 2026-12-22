"""Exercise the Docker installer with isolated files and simulated services."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DebianDockerTests:
    def setUp(self):
        self.source = ROOT / f'debian{self.version}-docker-init.sh'
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = self.root / 'etc/apt/sources.list.d'
        self.sources.mkdir(parents=True)
        (self.root / 'run/systemd/system').mkdir(parents=True)
        (self.root / 'etc/vim').mkdir()
        (self.root / 'etc/ssh').mkdir()
        self.ssh_config = self.root / 'etc/ssh/sshd_config'
        self.ssh_config.write_text('Port 22\nPasswordAuthentication no\n')
        self.bashrc = self.root / 'etc/bash.bashrc'
        self.bashrc.write_text('# existing settings\n')
        (self.root / 'proc').mkdir()
        self.meminfo = self.root / 'proc/meminfo'
        self.meminfo.write_text('MemTotal: 8192 kB\nMemAvailable: 4096 kB\n')
        self.swaps = self.root / 'proc/swaps'
        self.swaps.write_text('/dev/zram0 partition 1024 0 100\n')
        self.swapfile = self.root / 'swapfile'
        self.fstab = self.root / 'etc/fstab'
        self.fstab.write_text('/dev/root / ext4 defaults 0 1\n')
        self.timezone = self.root / 'timezone'
        self.timezone.write_text('UTC\n')
        self.script = self.source.read_text().replace('(( EUID == 0 ))', 'true')
        self.script = self.script.replace('/usr/sbin/sshd', 'fake_sshd')
        for prefix in ('/etc/', '/run/', '/root/', '/serverdata', '/swapfile', '/proc/'):
            self.script = self.script.replace(prefix, str(self.root) + prefix)

    def install(self, system='debian', version=None, arch='amd64', conflict='',
                configure_ssh=None, fail_reload=False, fail_swap=False,
                timezone=None, primary_zone='Asia/Shanghai', backup_zone='',
                cloud_agents='missing'):
        if version is None:
            version = self.version
        (self.root / 'etc/os-release').write_text(f'ID={system}\nVERSION_ID={version}\n')
        stubs = r"""
dpkg() { echo "$arch"; }
dpkg-query() { [[ ${!#} == "$conflict" ]] && echo installed; }
apt-get() { echo "apt-get $*"; }
git() {
    echo "git $*"
    [[ $1 == clone && $2 == --depth && $3 == 1 ]] || return 1
    mkdir -p "$5/.git"
    cat > "$5/acme.sh" <<'ACME'
#!/bin/sh
case "$1" in
    --install)
        echo "acme.sh $*"
        [ "$PWD" = "$3-src" ] || exit 1
        cp ./acme.sh "$3/acme.sh" && chmod +x "$3/acme.sh" ;;
    --home) [ "$3" = --version ] && echo "acme.sh version checked" ;;
    *) exit 1 ;;
esac
ACME
}
swapon() {
    echo "swapon $1"
    [[ $1 == "$PWD/swapfile" ]] || return 1
    if [[ $fail_swap == 1 && ! -e swap.failed ]]; then touch swap.failed; return 1; fi
    local kib=$(( ($(stat -c %s "$1") - $(getconf PAGESIZE)) / 1024 ))
    echo "$1 file $kib 0 -2" >> proc/swaps
}
swapoff() {
    echo "swapoff $1"
    [[ $1 == "$PWD/swapfile" ]] || return 1
    awk -v file="$1" '$1 != file' proc/swaps > proc/new && mv proc/new proc/swaps
}
sysctl() {
    case "$1" in
        -q)
            [[ $2 == -p && $3 == "$PWD/etc/sysctl.d/99-zz-docker-host-swappiness.conf" ]] || return 1
            awk '$1 == "vm.swappiness" { print $3 }' "$3" > proc/swappiness ;;
        -n) [[ $2 == vm.swappiness ]] && cat proc/swappiness ;;
        *) return 1 ;;
    esac
}
curl() {
    case "${!#}" in
        https://ipinfo.io/timezone) echo primary >> providers; echo "$primary_zone"; return ;;
        https://ipapi.co/timezone/) echo backup >> providers; echo "$backup_zone"; return ;;
    esac
    echo "curl $*"
    echo '-----BEGIN PGP PUBLIC KEY BLOCK-----' > "${!#}"
}
timedatectl() {
    case "$1" in
        show) cat timezone ;;
        set-timezone) echo "$2" > timezone ;;
        *) return 1 ;;
    esac
}
systemctl() {
    echo "systemctl $*" >&2
    case "$*" in
        'show -p LoadState --value '*.service)
            if [[ $cloud_agents == missing ]]; then echo not-found; else echo loaded; fi ;;
        'disable --now aliyun.service') [[ $cloud_agents != refused ]] ;;
        'is-active --quiet cloudmonitor.service') [[ $cloud_agents == restarted ]] ;;
        'is-active --quiet '*|'is-enabled --quiet '*)
            case "${!#}" in
                AssistDaemon.service|aliyun.service|cloudmonitor.service) return 1 ;;
                *) return 0 ;;
            esac ;;
        'show -p LoadState --value ssh.socket') echo not-found ;;
        'show -p MainPID --value ssh.service') echo 123 ;;
        'reload ssh.service') [[ $fail_reload == 0 ]] ;;
        *) echo "systemctl $*" ;;
    esac
}
fake_sshd() {
    if [[ $1 == -T ]]; then
        awk '$1 == "Port" {print "port", $2; print "listenaddress 0.0.0.0:" $2}' etc/ssh/sshd_config
    fi
}
ss() { echo 'LISTEN 0 128 0.0.0.0:2424 0.0.0.0:* users:(("sshd",pid=123,fd=3))'; }
journalctl() { :; }
docker() { echo "docker $*"; }
"""
        env = {'PATH': '/usr/sbin:/usr/bin:/bin', 'arch': arch, 'conflict': conflict,
               'cloud_agents': cloud_agents,
               'primary_zone': primary_zone, 'backup_zone': backup_zone,
               'fail_reload': str(int(fail_reload)), 'fail_swap': str(int(fail_swap))}
        if timezone is not None:
            env['SERVER_TIMEZONE'] = timezone
        if configure_ssh is not None:
            env['CONFIGURE_SSH_PORT'] = configure_ssh
        return subprocess.run(['bash', '-c', stubs + self.script], cwd=self.root,
                              env=env, text=True, capture_output=True, timeout=10)

    def test_unsupported_system_or_conflict_stops_before_apt(self):
        for params in (dict(system='ubuntu', version='22.04'), dict(version=self.other_version),
                       dict(arch='i386'), dict(conflict='containerd'), dict(conflict='docker.io')):
            with self.subTest(params=params):
                result = self.install(**params)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('apt-get ', result.stdout)
                self.assertEqual(list(self.sources.iterdir()), [])
                self.assertFalse((self.root / 'serverdata').exists())
                self.assertFalse(self.swapfile.exists())

    def test_acme_shallow_install_and_rerun_preserve_account(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        home = self.root / 'serverdata/server_docker/acme'
        self.assertIn('ca-certificates curl git openssl', result.stdout)
        self.assertIn(f'git clone --depth 1 https://github.com/acmesh-official/acme.sh.git {home}-src',
                      result.stdout)
        self.assertIn(f'acme.sh --install --home {home} --nocron --noprofile', result.stdout)
        self.assertIn('acme.sh version checked', result.stdout)
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        (home / 'account.conf').write_text('keep')
        old = (home / 'acme.sh').stat().st_ino
        again = self.install()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn('git clone', again.stdout)
        self.assertNotIn('acme.sh --install', again.stdout)
        self.assertIn('acme.sh version checked', again.stdout)
        self.assertEqual((home / 'acme.sh').stat().st_ino, old)
        self.assertEqual((home / 'account.conf').read_text(), 'keep')

    def test_acme_shared_parent_keeps_writer_access_and_protects_install(self):
        parent = self.root / 'serverdata/server_docker'
        parent.mkdir(parents=True)
        parent.chmod(0o707)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(parent.stat().st_mode & 0o7777, 0o1707)

    def test_acme_rejects_symlink_instead_of_changing_target(self):
        parent = self.root / 'serverdata/server_docker'
        parent.mkdir(parents=True)
        (parent / 'acme').symlink_to(self.root / 'etc', target_is_directory=True)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unsafe ACME directory', result.stderr)
        self.assertFalse((self.root / 'etc/acme.sh').exists())

    def test_only_installed_alibaba_agents_are_disabled_in_order(self):
        absent = self.install()
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertNotIn('systemctl disable --now', absent.stderr)
        result = self.install(cloud_agents='installed')
        self.assertEqual(result.returncode, 0, result.stderr)
        stopped = [line for line in result.stderr.splitlines()
                   if line.startswith('systemctl disable ')]
        self.assertEqual(stopped, [
            'systemctl disable --now AssistDaemon.service',
            'systemctl disable --now aliyun.service',
            'systemctl disable --now cloudmonitor.service',
        ])
        self.assertNotIn('Cloud agents requiring manual disable', result.stdout)

    def test_cloud_agent_failure_is_reported_without_aborting_docker_setup(self):
        for state, unit in [('refused', 'aliyun.service'), ('restarted', 'cloudmonitor.service')]:
            with self.subTest(state=state):
                result = self.install(cloud_agents=state, configure_ssh='0')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Docker installation complete', result.stdout)
                self.assertIn('systemctl disable --now cloudmonitor.service', result.stderr)
                self.assertIn(f'Cloud agents requiring manual disable: {unit}', result.stdout)

    def test_swappiness_overrides_cloud_default_and_survives_reruns(self):
        directory = self.root / 'etc/sysctl.d'
        directory.mkdir()
        cloud = directory / '99-apsara-sysctl.conf'
        cloud.write_text('vm.swappiness = 0\n')
        config = directory / '99-zz-docker-host-swappiness.conf'
        for _ in range(2):
            (self.root / 'proc/swappiness').write_text('0\n')
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.root / 'proc/swappiness').read_text(), '10\n')
            self.assertEqual(cloud.read_text(), 'vm.swappiness = 0\n')
            self.assertEqual(sorted(directory.glob('*.conf')), [cloud, config])
            self.assertEqual(config.read_text(), 'vm.swappiness = 10\n')

    def test_swap_matches_ram_and_is_reused_after_restart(self):
        original = self.fstab.read_text()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.swapfile.stat().st_size, 8192 * 1024 + os.sysconf('SC_PAGE_SIZE'))
        self.assertEqual(self.swapfile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.fstab.read_text(), original + f'{self.swapfile} none swap sw 0 0\n')
        inode = self.swapfile.stat().st_ino
        again = self.install()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn('swapon ', again.stdout)
        self.assertNotIn('swapoff ', again.stdout)
        self.swaps.write_text('')
        self.fstab.write_text(original + f'{self.swapfile} none swap noauto,pri=1 0 0\n'
                              f'{self.swapfile} none swap sw 0 0\n')
        resumed = self.install()
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(self.swapfile.stat().st_ino, inode)
        self.assertIn(f'{self.swapfile} file 8192 ', self.swaps.read_text())
        self.assertEqual(self.fstab.read_text().count(str(self.swapfile)), 1)
        self.assertNotIn('noauto', self.fstab.read_text())
        self.assertIn('pri=1', self.fstab.read_text())

    def test_swap_resize_recovers_previous_file_on_failure(self):
        self.assertEqual(self.install().returncode, 0)
        previous = self.swapfile.stat().st_ino
        self.meminfo.write_text('MemTotal: 16384 kB\nMemAvailable: 8192 kB\n')
        failed = self.install(fail_swap=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.swapfile.stat().st_ino, previous)
        self.assertIn(f'{self.swapfile} file 8192 ', self.swaps.read_text())
        updated = self.install()
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn(f'{self.swapfile} file 16384 ', self.swaps.read_text())
        self.assertIn('/dev/zram0 partition 1024', self.swaps.read_text())
        self.assertEqual(self.fstab.read_text().count(str(self.swapfile)), 1)

    def test_non_swap_file_is_not_overwritten(self):
        original = self.fstab.read_bytes()
        self.swapfile.write_text('keep')
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(self.swapfile.read_text(), 'keep')
        self.assertEqual(self.fstab.read_bytes(), original)

    def test_symlink_is_rejected_before_accessing_its_target(self):
        self.swapfile.symlink_to(self.fstab)
        original = self.fstab.read_bytes()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('symlink', result.stderr)
        self.assertTrue(self.swapfile.is_symlink())
        self.assertEqual(self.fstab.read_bytes(), original)

    def test_resize_leaves_active_swap_alone_when_ram_is_too_low(self):
        self.assertEqual(self.install().returncode, 0)
        self.meminfo.write_text('MemTotal: 16384 kB\nMemAvailable: 512 kB\n')
        self.swaps.write_text(f'{self.swapfile} file 8192 1024 -2\n')
        previous = self.swapfile.stat().st_ino
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('swapoff ', result.stdout)
        self.assertEqual(self.swapfile.stat().st_ino, previous)
        self.assertEqual(self.swaps.read_text(), f'{self.swapfile} file 8192 1024 -2\n')

    def test_host_settings_and_idempotent_rerun(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('tmux vim openssh-server iproute2 python3', result.stdout)
        self.assertIn('systemctl reload ssh.service', result.stderr)
        self.assertIn('Port 2424\n', self.ssh_config.read_text())
        self.assertNotIn('\nPort 22\n', self.ssh_config.read_text())
        self.assertIn('PasswordAuthentication no', self.ssh_config.read_text())
        data = self.root / 'serverdata'
        directories = (data, data / 'mysql', data / 'wwwroot')
        for directory in directories:
            self.assertTrue(directory.is_dir())
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
            directory.chmod(0o750)
            (directory / 'existing').write_text('keep')
        previous_config = self.ssh_config.read_text()
        again = self.install()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.ssh_config.read_text(), previous_config)
        for directory in directories:
            self.assertEqual(directory.stat().st_mode & 0o777, 0o750)
            self.assertEqual((directory / 'existing').read_text(), 'keep')
        self.assertEqual(self.bashrc.read_text().count("alias ll='ls $LS_OPTIONS -l'"), 1)
        vimrc = (self.root / 'etc/vim/vimrc.local').read_text()
        self.assertEqual(vimrc.count(f'augroup Debian{self.version}InitMouse'), 1)
        self.assertIn('\nset mouse=\n', vimrc)
        self.assertIn('autocmd VimEnter', vimrc)

    def test_missing_web_root_is_created_without_touching_existing_mysql(self):
        data = self.root / 'serverdata'
        mysql = data / 'mysql'
        mysql.mkdir(parents=True, mode=0o700)
        (mysql / 'existing').write_text('keep')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((data / 'wwwroot').is_dir())
        self.assertEqual(mysql.stat().st_mode & 0o777, 0o700)
        self.assertEqual((mysql / 'existing').read_text(), 'keep')

    def test_ssh_failure_restores_config(self):
        original = self.ssh_config.read_bytes()
        result = self.install(fail_reload=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SSH port change failed', result.stderr)
        self.assertEqual(self.ssh_config.read_bytes(), original)

    def test_keep_ssh_configuration_and_custom_ll(self):
        original = self.ssh_config.read_bytes()
        self.bashrc.write_text("alias ll='ls -lA'\n")
        result = self.install(configure_ssh='0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ssh_config.read_bytes(), original)
        self.assertNotIn('reload ssh.service', result.stderr)
        self.assertEqual(self.bashrc.read_text(), "alias ll='ls -lA'\n")

    def test_standalone_installers_share_the_tested_ssh_migration(self):
        full = (ROOT / 'debian12-llm-init.sh').read_text()
        shared = full[full.index('rewrite_ssh_port() {'):full.index('ensure_chrome_key() {')]
        self.assertIn(shared.replace('debian12-', f'debian{self.version}-'), self.source.read_text())

    def test_fresh_install_and_rerun(self):
        first = self.install(arch='arm64')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn('https://download.docker.com/linux/debian/gpg', first.stdout)
        self.assertIn('docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin',
                      first.stdout)
        self.assertIn('systemctl enable --now containerd.service docker.service', first.stdout)
        source = self.sources / 'docker.sources'
        content = source.read_text()
        self.assertIn(f'URIs: https://download.docker.com/linux/debian\nSuites: {self.suite}\n', content)
        self.assertIn('Architectures: arm64\n', content)
        self.assertIn(f'Signed-By: {self.root}/etc/apt/keyrings/docker.asc', content)
        source.write_text(content + '# preserved\n')
        again = self.install(arch='arm64')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn('curl -', again.stdout)
        self.assertEqual(source.read_text(), content + '# preserved\n')

    def test_existing_list_is_reused_but_duplicate_or_wrong_source_is_rejected(self):
        legacy = self.sources / 'docker.list'
        legacy.write_text('deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.gpg] '
                          f'https://download.docker.com/linux/debian {self.suite} stable\n')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        source = self.sources / 'docker.sources'
        self.assertFalse(source.exists())
        source.write_text('URIs: https://download.docker.com/linux/debian\n'
                          f'Suites: {self.other_suite}\nComponents: stable\n')
        for duplicate in (True, False):
            if not duplicate:
                legacy.unlink()
            result = self.install()
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('apt-get ', result.stdout)


class Debian12DockerTests(DebianDockerTests, unittest.TestCase):
    version, suite = '12', 'bookworm'
    other_version, other_suite = '13', 'trixie'


class Debian13DockerTests(DebianDockerTests, unittest.TestCase):
    version, suite = '13', 'trixie'
    other_version, other_suite = '12', 'bookworm'

    def test_tmux_colour_reply_timeout_is_version_scoped_and_idempotent(self):
        config = self.root / 'etc/tmux.conf'
        config.write_text('# set -s escape-time 0\nset -g history-limit 5000\n')
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
        content = config.read_text()
        self.assertIn('set -g history-limit 5000', content)
        self.assertEqual(content.count('%if #{m:3.5*,#{version}}\nset -s escape-time 200\n%endif'), 1)

    def test_tmux_respects_existing_server_timeout(self):
        config = self.root / 'etc/tmux.conf'
        custom = 'set-option -sg escape-time 350\n'
        config.write_text(custom)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.read_text(), custom)

    def test_default_timezone_and_fallback(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.timezone.read_text().strip(), 'Asia/Shanghai')
        self.assertEqual((self.root / 'providers').read_text().splitlines(), ['primary'])
        result = self.install(primary_zone='../../etc/passwd', backup_zone='America/New_York')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.timezone.read_text().strip(), 'America/New_York')
        result = self.install(primary_zone='<html>error</html>', backup_zone='')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Keeping America/New_York', result.stdout)
        self.assertEqual(self.timezone.read_text().strip(), 'America/New_York')

    def test_timezone_override_and_keep_skip_geolocation(self):
        for zone in ('Europe/Berlin', 'keep'):
            result = self.install(timezone=zone)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.timezone.read_text().strip(), 'Europe/Berlin')
        invalid = self.install(timezone='Invalid/Zone')
        self.assertNotEqual(invalid.returncode, 0)
        self.assertEqual(self.timezone.read_text().strip(), 'Europe/Berlin')
        self.assertFalse((self.root / 'providers').exists())


if __name__ == '__main__':
    unittest.main()
