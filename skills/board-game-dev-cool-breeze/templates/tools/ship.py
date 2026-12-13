#!/usr/bin/env python3
"""Build a release once on this machine, ship it to a small host, verify it.

    python3 tools/ship.py build   [--goos linux] [--goarch amd64] [--out DIR]
    python3 tools/ship.py push    BUNDLE [--host H] [--dir D] [--url U] [--dry-run]
    python3 tools/ship.py verify  --url U --build SHA
    python3 tools/ship.py release [build options] [push options]

`build` exports the committed HEAD (never uncommitted edits) with git archive,
installs frozen dependencies, builds the static client and cross-compiles the
server for the target, with the commit SHA injected for /health. The bundle
holds release.json, bin/<name>, static/ and kit/ (the hosting script and its
config from the same commit). Nothing compiles on the target.

`push` copies kit/ into the target directory and the bundle into
<dir>/.self-host/releases/<bundle>/ with rsync, runs
`self_host.py redeploy --prebuilt` there over ssh (the candidate is
health-checked before the old server stops), then runs `verify`.

`verify` reads <url>/health from this machine and requires the expected game
and build; it reports that vantage point.

Target details never live in git. Each comes from its flag, else the
environment (BGD_DEPLOY_HOST, BGD_DEPLOY_DIR, the URL derived from
BGD_DEFAULT_DOMAIN), else the gitignored .self-host/deploy.json
({"host": ..., "dir": ..., "url": ..., "pinned_origin": ..., "self_host_args": [...]};
a pinned_origin wins over the URL derived from BGD_DEFAULT_DOMAIN). The target
directory defaults to ~/<project name>.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import self_host as host  # noqa: E402  (the hosting script is the config reader)

DEPLOY_FILE = host.STATE / 'deploy.json'
# The files a target needs to run self_host.py against a prebuilt bundle.
KIT_FILES = ('self_host.py', 'Makefile', 'tools/project.json', 'tools/heavy.py')
RELEASES = '.self-host/releases'
HOST_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._@-]*')
DIR_RE = re.compile(r'(~/|/)?[A-Za-z0-9._][A-Za-z0-9._/-]*')
PLATFORM_RE = re.compile(r'[a-z0-9]+')


def run(argv, *, cwd=ROOT, capture=False, dry_run=False):
    argv = [str(a) for a in argv]
    if dry_run:
        print('+ ' + shlex.join(argv), flush=True)
        return subprocess.CompletedProcess(argv, 0, '', '')
    return subprocess.run(argv, cwd=cwd, check=True, text=True, capture_output=capture)


def committed_sha():
    sha = run(['git', '-C', ROOT, 'rev-parse', '--short=12', 'HEAD'], capture=True).stdout.strip()
    if subprocess.run(['git', '-C', str(ROOT), 'diff', '--quiet', 'HEAD', '--']).returncode != 0:
        print(f'ship: uncommitted edits are not shipped; building HEAD {sha}', file=sys.stderr)
    return sha


def build(goos='linux', goarch='amd64', out=None, work=None):
    """Build one release bundle from HEAD and return its directory."""
    if not (PLATFORM_RE.fullmatch(goos) and PLATFORM_RE.fullmatch(goarch)):
        raise ValueError('GOOS and GOARCH are lowercase words such as linux and amd64')
    sha = committed_sha()
    work_root = Path(work or os.environ.get('BGD_SHIP_WORK_DIR') or host.STATE / 'ship').expanduser()
    out_root = Path(out).expanduser() if out else work_root / 'releases'
    name = f'{host.NAME}-{sha}-{goos}-{goarch}'
    work_root.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)
    source = Path(tempfile.mkdtemp(prefix=f'source-{sha}-', dir=work_root))
    partial = out_root / f'{name}.partial'
    try:
        with tempfile.TemporaryDirectory(dir=work_root) as scratch:
            archive = Path(scratch) / 'source.tar'
            run(['git', '-C', ROOT, 'archive', '--format=tar', '-o', archive, sha])
            with tarfile.open(archive) as tar:
                tar.extractall(source, filter='data')
        server = host.project_path(source, host.HOSTING['server_dir'])
        web = host.project_path(source, host.HOSTING['web_dir'])
        static = host.project_path(source, host.HOSTING['static_dir'])
        host.guarded('install', ['pnpm', 'install', '--frozen-lockfile', '--prefer-offline'], cwd=source)
        host.guarded('build', ['pnpm', '--dir', str(web), 'build'], cwd=source)
        if not (static / '200.html').is_file():
            raise RuntimeError('static build lacks the 200.html fallback')
        if partial.exists():
            shutil.rmtree(partial)
        (partial / 'bin').mkdir(parents=True)
        binary = partial / 'bin' / host.NAME
        # The guard passes only allowlisted variables, so the target goes on argv.
        host.guarded('build', ['env', f'GOOS={goos}', f'GOARCH={goarch}', 'CGO_ENABLED=0',
                               'go', 'build', '-trimpath', *host.server_build_args(sha),
                               '-o', str(binary), host.HOSTING['server_package']], cwd=server)
        if not binary.is_file():
            raise RuntimeError('cross-compiled binary is missing')
        shutil.copytree(static, partial / 'static')
        for relative in KIT_FILES:
            target = partial / 'kit' / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, target)
        manifest = {'name': host.NAME, 'build_sha': sha, 'goos': goos, 'goarch': goarch,
                    'go_toolchain': host.GO_TOOLCHAIN}
        (partial / host.RELEASE_MANIFEST).write_text(json.dumps(manifest, indent=2) + '\n')
        bundle = out_root / name
        if bundle.exists():
            shutil.rmtree(bundle)
        partial.replace(bundle)
        return bundle
    finally:
        shutil.rmtree(source, ignore_errors=True)
        shutil.rmtree(partial, ignore_errors=True)


def saved_target(path=None):
    path = DEPLOY_FILE if path is None else path
    return json.loads(path.read_text()) if path.exists() else {}


def remote_dir(value):
    """A target directory for rsync and ssh: ~/x becomes x, relative to the
    remote home; an absolute path stays. Refuses anything shell-active."""
    if not DIR_RE.fullmatch(value) or '..' in value.split('/'):
        raise ValueError('target directory must be a plain ~/relative, relative or absolute path')
    return value[2:] if value.startswith('~/') else value


def resolve_target(*, host_name=None, directory=None, url=None, env=None, saved=None):
    env = os.environ if env is None else env
    saved = saved_target() if saved is None else saved
    target = host_name or env.get('BGD_DEPLOY_HOST') or saved.get('host')
    if not target:
        raise ValueError('set BGD_DEPLOY_HOST, pass --host or write .self-host/deploy.json')
    if not HOST_RE.fullmatch(target):
        raise ValueError('deploy host must be an ssh host name or alias')
    directory = directory or env.get('BGD_DEPLOY_DIR') or saved.get('dir') or f'~/{host.NAME}'
    if not url:
        url = saved.get('pinned_origin') or (host.default_url(env) if env.get('BGD_DEFAULT_DOMAIN') else saved.get('url'))
    if not url:
        raise ValueError('set BGD_DEFAULT_DOMAIN, pass --url or write .self-host/deploy.json')
    extra = saved.get('self_host_args', [])
    if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
        raise ValueError('deploy.json self_host_args must be a list of strings')
    return target, remote_dir(directory), host.parse_site_url(url).origin, extra


def push(bundle, *, host_name=None, directory=None, url=None, self_host_args=(), dry_run=False,
         env=None, saved=None):
    manifest, _, _ = host.read_release(bundle)
    bundle = Path(bundle).expanduser().resolve()
    target, directory, origin, saved_args = resolve_target(
        host_name=host_name, directory=directory, url=url, env=env, saved=saved)
    release = f'{RELEASES}/{bundle.name}'
    remote = f'cd {shlex.quote(directory)} && python3 self_host.py ' + shlex.join(
        ['redeploy', '--prebuilt', release, '--url', origin, *saved_args, *self_host_args])
    ssh = ['ssh', '-o', 'BatchMode=yes', target]
    run([*ssh, f'mkdir -p {shlex.quote(directory + "/" + RELEASES)}'], dry_run=dry_run)
    run(['rsync', '-a', f'{bundle}/kit/', f'{target}:{directory}/'], dry_run=dry_run)
    run(['rsync', '-a', '--delete', '--exclude', '/kit/', f'{bundle}/', f'{target}:{directory}/{release}/'],
        dry_run=dry_run)
    run([*ssh, remote], dry_run=dry_run)
    if dry_run:
        print(f'+ verify {origin}{host.HOSTING["health_path"]} reports build {manifest["build_sha"]}')
        return origin
    verify(origin, manifest['build_sha'])
    return origin


def verify(url, sha, *, timeout=60.0, opener=None):
    """Require <url>/health to report this game and build, from this machine."""
    endpoint = host.parse_site_url(url).origin + host.HOSTING['health_path']
    key = host.HOSTING.get('health_build_key', 'build')
    opener = opener or urllib.request.build_opener()  # Honours the caller's proxy variables.
    deadline = time.monotonic() + timeout
    last = 'no response'
    while True:
        try:
            with opener.open(endpoint, timeout=5) as response:
                body = json.loads(response.read())
            if body.get('game') == host.NAME and body.get(key) == sha:
                print(f'verified {endpoint}: game {host.NAME}, build {sha} (probed from this machine)')
                return body
            last = f'reported game {body.get("game")!r}, build {body.get(key)!r}'
        except (OSError, urllib.error.URLError, ValueError, AttributeError) as exc:
            last = str(exc)
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{endpoint} did not report build {sha}: {last}')
        time.sleep(2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    build_options = argparse.ArgumentParser(add_help=False)
    build_options.add_argument('--goos', default='linux')
    build_options.add_argument('--goarch', default='amd64')
    build_options.add_argument('--out', help='bundle parent directory (default .self-host/ship/releases)')
    push_options = argparse.ArgumentParser(add_help=False)
    push_options.add_argument('--host', dest='host_name', help='ssh host (default BGD_DEPLOY_HOST)')
    push_options.add_argument('--dir', dest='directory', help='target directory (default BGD_DEPLOY_DIR, else ~/<name>)')
    push_options.add_argument('--url', help='public origin (default from BGD_DEFAULT_DOMAIN)')
    push_options.add_argument('--self-host-arg', action='append', default=[],
                              help='extra argument for the remote self_host.py redeploy (repeatable)')
    push_options.add_argument('--dry-run', action='store_true', help='print the transfer and remote commands only')
    sub.add_parser('build', parents=[build_options])
    push_parser = sub.add_parser('push', parents=[push_options])
    push_parser.add_argument('bundle')
    verify_parser = sub.add_parser('verify')
    verify_parser.add_argument('--url', required=True)
    verify_parser.add_argument('--build', required=True)
    sub.add_parser('release', parents=[build_options, push_options])
    args = parser.parse_args(argv)
    try:
        if args.command == 'verify':
            verify(args.url, args.build)
            return 0
        if args.command in ('build', 'release'):
            bundle = build(args.goos, args.goarch, args.out)
            print(f'bundle {bundle}', flush=True)
        else:
            bundle = args.bundle
        if args.command in ('push', 'release'):
            origin = push(bundle, host_name=args.host_name, directory=args.directory, url=args.url,
                          self_host_args=args.self_host_arg, dry_run=args.dry_run)
            if not args.dry_run:
                print(f'Serving {origin}', flush=True)
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f'ship: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
