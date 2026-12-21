"""Exercise the Docker installer with a private apt directory and stub commands."""
from pathlib import Path
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'debian12-docker-init.sh'


class DebianDockerTests(unittest.TestCase):
    def setUp(self):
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
        self.script = SOURCE.read_text().replace('(( EUID == 0 ))', 'true')
        self.script = self.script.replace('/usr/sbin/sshd', 'fake_sshd')
        for prefix in ('/etc/', '/run/', '/root/', '/serverdata'):
            self.script = self.script.replace(prefix, str(self.root) + prefix)

    def install(self, system='debian', version='12', arch='amd64', conflict='',
                configure_ssh=None, fail_reload=False):
        (self.root / 'etc/os-release').write_text(f'ID={system}\nVERSION_ID={version}\n')
        stubs = r"""
dpkg() { echo "$arch"; }
dpkg-query() { [[ ${!#} == "$conflict" ]] && echo installed; }
apt-get() { echo "apt-get $*"; }
curl() {
    echo "curl $*"
    echo '-----BEGIN PGP PUBLIC KEY BLOCK-----' > "${!#}"
}
systemctl() {
    echo "systemctl $*" >&2
    case "$*" in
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
        env = {'PATH': '/usr/bin:/bin', 'arch': arch, 'conflict': conflict,
               'fail_reload': str(int(fail_reload))}
        if configure_ssh is not None:
            env['CONFIGURE_SSH_PORT'] = configure_ssh
        return subprocess.run(['bash', '-c', stubs + self.script], cwd=self.root,
                              env=env, text=True, capture_output=True, timeout=10)

    def test_unsupported_system_or_conflict_stops_before_apt(self):
        for params in (dict(system='ubuntu', version='22.04'), dict(version='13'),
                       dict(arch='i386'), dict(conflict='containerd'), dict(conflict='docker.io')):
            with self.subTest(params=params):
                result = self.install(**params)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('apt-get ', result.stdout)
                self.assertEqual(list(self.sources.iterdir()), [])
                self.assertFalse((self.root / 'serverdata').exists())

    def test_host_settings_and_idempotent_rerun(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('tmux vim openssh-server iproute2 python3', result.stdout)
        self.assertIn('systemctl reload ssh.service', result.stderr)
        self.assertIn('Port 2424\n', self.ssh_config.read_text())
        self.assertNotIn('\nPort 22\n', self.ssh_config.read_text())
        self.assertIn('PasswordAuthentication no', self.ssh_config.read_text())
        data = self.root / 'serverdata'
        self.assertTrue(data.is_dir())
        data.chmod(0o750)
        (data / 'existing').write_text('keep')
        previous_config = self.ssh_config.read_text()
        again = self.install()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.ssh_config.read_text(), previous_config)
        self.assertEqual(data.stat().st_mode & 0o777, 0o750)
        self.assertEqual((data / 'existing').read_text(), 'keep')
        self.assertEqual(self.bashrc.read_text().count("alias ll='ls $LS_OPTIONS -l'"), 1)
        vimrc = (self.root / 'etc/vim/vimrc.local').read_text()
        self.assertEqual(vimrc.count('augroup Debian12InitMouse'), 1)
        self.assertIn('\nset mouse=\n', vimrc)
        self.assertIn('autocmd VimEnter', vimrc)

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
        full = SOURCE.with_name('debian12-llm-init.sh').read_text()
        shared = full[full.index('rewrite_ssh_port() {'):full.index('ensure_chrome_key() {')]
        self.assertIn(shared, SOURCE.read_text())

    def test_fresh_install_and_rerun(self):
        first = self.install(arch='arm64')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn('https://download.docker.com/linux/debian/gpg', first.stdout)
        self.assertIn('docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin',
                      first.stdout)
        self.assertIn('systemctl enable --now containerd.service docker.service', first.stdout)
        source = self.sources / 'docker.sources'
        content = source.read_text()
        self.assertIn('URIs: https://download.docker.com/linux/debian\nSuites: bookworm\n', content)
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
                          'https://download.docker.com/linux/debian bookworm stable\n')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        source = self.sources / 'docker.sources'
        self.assertFalse(source.exists())
        source.write_text('URIs: https://download.docker.com/linux/debian\n'
                          'Suites: trixie\nComponents: stable\n')
        for duplicate in (True, False):
            if not duplicate:
                legacy.unlink()
            result = self.install()
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('apt-get ', result.stdout)


if __name__ == '__main__':
    unittest.main()
