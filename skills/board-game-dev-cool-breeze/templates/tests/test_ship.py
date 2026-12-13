"""tools/ship.py contract tests: no network, no ssh, no live hosting state."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ship_tool', ROOT / 'tools/ship.py')
ship = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ship
spec.loader.exec_module(ship)
NAME = ship.host.NAME


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                               'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.test',
                               'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.test'}).stdout.strip()


class ShipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def bundle(self, sha='0123456789ab'):
        bundle = self.root / f'{NAME}-{sha}-linux-amd64'
        (bundle / 'bin').mkdir(parents=True)
        (bundle / 'static').mkdir()
        (bundle / 'kit').mkdir()
        (bundle / 'bin' / NAME).write_text('binary')
        (bundle / 'static/200.html').write_text('html')
        (bundle / 'release.json').write_text(json.dumps({'name': NAME, 'build_sha': sha}))
        return bundle

    def test_target_precedence_is_flag_then_environment_then_private_file(self):
        saved = {'host': 'file-host', 'dir': '~/from-file', 'url': 'https://file.example.test'}
        env = {'BGD_DEPLOY_HOST': 'env-host', 'BGD_DEPLOY_DIR': '/srv/env', 'BGD_DEFAULT_DOMAIN': 'example.test'}
        self.assertEqual(ship.resolve_target(env={}, saved=saved),
                         ('file-host', 'from-file', 'https://file.example.test', []))
        self.assertEqual(ship.resolve_target(env=env, saved=saved),
                         ('env-host', '/srv/env', f'https://{NAME}.example.test', []))
        self.assertEqual(ship.resolve_target(host_name='cli-host', directory='~/cli', url='http://cli.example.test',
                                             env=env, saved=saved),
                         ('cli-host', 'cli', 'http://cli.example.test', []))
        self.assertEqual(ship.resolve_target(env={'BGD_DEPLOY_HOST': 'h', 'BGD_DEFAULT_DOMAIN': 'example.test'},
                                             saved={})[1], NAME)

    def test_project_origin_overrides_shared_domain_but_not_explicit_url(self):
        env = {'BGD_DEPLOY_HOST': 'test', 'BGD_DEFAULT_DOMAIN': 'example.test'}
        saved = {'pinned_origin': 'https://primary.example.test'}
        self.assertEqual(ship.resolve_target(env=env, saved=saved)[2], saved['pinned_origin'])
        self.assertEqual(ship.resolve_target(url='https://other.example.test', env=env, saved=saved)[2],
                         'https://other.example.test')

    def test_target_needs_host_and_url_and_refuses_shell_active_values(self):
        with self.assertRaisesRegex(ValueError, 'BGD_DEPLOY_HOST'):
            ship.resolve_target(env={}, saved={})
        with self.assertRaisesRegex(ValueError, 'BGD_DEFAULT_DOMAIN'):
            ship.resolve_target(env={'BGD_DEPLOY_HOST': 'h'}, saved={})
        for bad in ('-oProxyCommand=x', 'a b', 'h;id', '$(id)', ''):
            with self.subTest(host=bad), self.assertRaises(ValueError):
                ship.resolve_target(host_name=bad or None, env={'BGD_DEFAULT_DOMAIN': 'example.test'}, saved={})
        for bad in ('~/../x', 'a b', '$HOME/x', 'x;id', '-rf'):
            with self.subTest(directory=bad), self.assertRaises(ValueError):
                ship.remote_dir(bad)
        with self.assertRaises(ValueError):
            ship.resolve_target(host_name='h', url='https://example.test/path', env={}, saved={})

    def test_push_copies_kit_and_bundle_then_redeploys_prebuilt_and_verifies(self):
        bundle = self.bundle()
        calls = []
        with patch.object(ship, 'run', side_effect=lambda argv, **kw: calls.append([str(a) for a in argv])), \
             patch.object(ship, 'verify') as verify:
            origin = ship.push(bundle, env={'BGD_DEPLOY_HOST': 'target', 'BGD_DEFAULT_DOMAIN': 'example.test'},
                               saved={'self_host_args': ['--caddy-layout', 'fragment']})
        release = f'.self-host/releases/{bundle.name}'
        self.assertEqual(calls[0][:4], ['ssh', '-o', 'BatchMode=yes', 'target'])
        self.assertEqual(calls[0][4], f'mkdir -p {NAME}/.self-host/releases')
        self.assertEqual(calls[1], ['rsync', '-a', f'{bundle}/kit/', f'target:{NAME}/'])
        self.assertEqual(calls[2], ['rsync', '-a', '--delete', '--exclude', '/kit/', f'{bundle}/',
                                    f'target:{NAME}/{release}/'])
        self.assertEqual(calls[3][4], f'cd {NAME} && python3 self_host.py redeploy --prebuilt {release} '
                                      f'--url https://{NAME}.example.test --caddy-layout fragment')
        verify.assert_called_once_with(origin, '0123456789ab')

    def test_push_dry_run_prints_without_running(self):
        bundle = self.bundle()
        out = io.StringIO()
        with patch.object(ship.subprocess, 'run', side_effect=AssertionError('ran a command')), \
             patch.object(ship, 'verify', side_effect=AssertionError('probed the network')), redirect_stdout(out):
            ship.push(bundle, host_name='target', url='http://game.example.test', dry_run=True, env={}, saved={})
        text = out.getvalue()
        self.assertIn('+ ssh -o BatchMode=yes target', text)
        self.assertIn('--prebuilt .self-host/releases/', text)
        self.assertIn('reports build 0123456789ab', text)

    def test_push_refuses_a_bundle_for_another_game(self):
        bundle = self.bundle()
        (bundle / 'release.json').write_text(json.dumps({'name': 'other', 'build_sha': 'abc'}))
        with patch.object(ship, 'run', side_effect=AssertionError('shipped')):
            with self.assertRaises(ValueError):
                ship.push(bundle, host_name='target', url='http://example.test', env={}, saved={})

    def test_verify_requires_game_and_build(self):
        class Response(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
        class Opener:
            def __init__(self, body):
                self.body, self.urls = body, []
            def open(self, url, timeout):
                self.urls.append(url)
                return Response(json.dumps(self.body).encode())
        good = Opener({'ok': True, 'game': NAME, 'build': 'abc123'})
        with redirect_stdout(io.StringIO()):
            ship.verify('https://game.example.test', 'abc123', opener=good)
        self.assertEqual(good.urls, ['https://game.example.test/health'])
        for body in ({'game': NAME, 'build': 'other'}, {'game': 'other', 'build': 'abc123'}):
            with self.subTest(body=body), self.assertRaisesRegex(RuntimeError, 'abc123'):
                ship.verify('https://game.example.test', 'abc123', timeout=0, opener=Opener(body))

    def test_build_ships_committed_head_cross_compiled_with_its_sha(self):
        repo = self.root / 'repo'
        for relative in (*ship.KIT_FILES, 'pnpm-lock.yaml', 'server/main.go', 'web/package.json'):
            (repo / relative).parent.mkdir(parents=True, exist_ok=True)
            (repo / relative).write_text(f'committed {relative}')
        git(repo, 'init', '-q')
        git(repo, 'add', '.')
        git(repo, 'commit', '-q', '--no-gpg-sign', '-m', 'release')
        sha = git(repo, 'rev-parse', '--short=12', 'HEAD')
        (repo / 'self_host.py').write_text('uncommitted edit')
        commands = []
        def guarded(kind, argv, *, cwd):
            commands.append((kind, argv, Path(cwd)))
            if argv[:3] == ['pnpm', '--dir', argv[2]] and argv[-1] == 'build':
                (Path(argv[2]) / 'build').mkdir()
                (Path(argv[2]) / 'build/200.html').write_text('built html')
            if 'go' in argv:
                Path(argv[argv.index('-o') + 1]).write_text('linux binary')
        hosting = dict(ship.host.HOSTING, server_dir='server', web_dir='web', static_dir='web/build',
                       server_build_args=['-ldflags', '-X main.build={build_sha}'])
        with patch.object(ship, 'ROOT', repo), patch.object(ship.host, 'HOSTING', hosting), \
             patch.object(ship.host, 'guarded', side_effect=guarded), patch.dict(os.environ, {'BGD_SHIP_WORK_DIR': ''}), \
             redirect_stderr(io.StringIO()) as warning:
            bundle = ship.build('linux', 'amd64', out=self.root / 'out', work=self.root / 'work')
        self.assertIn('uncommitted edits are not shipped', warning.getvalue())
        self.assertEqual(bundle, self.root / 'out' / f'{NAME}-{sha}-linux-amd64')
        manifest = json.loads((bundle / 'release.json').read_text())
        self.assertEqual((manifest['name'], manifest['build_sha'], manifest['goos'], manifest['goarch']),
                         (NAME, sha, 'linux', 'amd64'))
        self.assertEqual((bundle / 'bin' / NAME).read_text(), 'linux binary')
        self.assertEqual((bundle / 'static/200.html').read_text(), 'built html')
        self.assertEqual((bundle / 'kit/self_host.py').read_text(), 'committed self_host.py')
        go = next(argv for _, argv, _ in commands if 'go' in argv)
        self.assertEqual(go[:4], ['env', 'GOOS=linux', 'GOARCH=amd64', 'CGO_ENABLED=0'])
        self.assertIn(f'-X main.build={sha}', go)
        self.assertEqual(commands[0][1][:3], ['pnpm', 'install', '--frozen-lockfile'])
        for _, _, cwd in commands:
            self.assertFalse(cwd.is_relative_to(repo))  # Never builds in the live checkout.
        self.assertEqual(sorted(p.name for p in (self.root / 'work').iterdir()), [])  # Source tree removed.
        ship.host.read_release(bundle)  # The target accepts what build wrote.

    def test_build_refuses_odd_platform_names(self):
        for goos, goarch in (('linux;id', 'amd64'), ('linux', '-x')):
            with self.subTest(goos=goos, goarch=goarch), self.assertRaises(ValueError):
                ship.build(goos, goarch, out=self.root, work=self.root)

    def test_no_target_details_in_the_tool(self):
        text = (ROOT / 'tools/ship.py').read_text()
        for env_name in ('BGD_DEPLOY_HOST', 'BGD_DEFAULT_DOMAIN', 'BGD_DEPLOY_DIR'):
            self.assertIn(env_name, text)
        self.assertNotRegex(text, r'https?://[a-z]')


if __name__ == '__main__':
    unittest.main()
