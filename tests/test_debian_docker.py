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
        self.script = SOURCE.read_text().replace('(( EUID == 0 ))', 'true')
        for prefix in ('/etc/', '/run/'):
            self.script = self.script.replace(prefix, str(self.root) + prefix)

    def install(self, system='debian', version='12', arch='amd64', conflict=''):
        (self.root / 'etc/os-release').write_text(f'ID={system}\nVERSION_ID={version}\n')
        stubs = r"""
dpkg() { echo "$arch"; }
dpkg-query() { [[ ${!#} == "$conflict" ]] && echo installed; }
apt-get() { echo "apt-get $*"; }
curl() {
    echo "curl $*"
    echo '-----BEGIN PGP PUBLIC KEY BLOCK-----' > "${!#}"
}
systemctl() { echo "systemctl $*"; }
docker() { echo "docker $*"; }
"""
        return subprocess.run(['bash', '-c', stubs + self.script], cwd=self.root,
                              env={'PATH': '/usr/bin:/bin', 'arch': arch, 'conflict': conflict},
                              text=True, capture_output=True, timeout=10)

    def test_unsupported_system_or_conflict_stops_before_apt(self):
        for params in (dict(system='ubuntu', version='22.04'), dict(version='13'),
                       dict(arch='i386'), dict(conflict='containerd'), dict(conflict='docker.io')):
            with self.subTest(params=params):
                result = self.install(**params)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('apt-get ', result.stdout)
                self.assertEqual(list(self.sources.iterdir()), [])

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
