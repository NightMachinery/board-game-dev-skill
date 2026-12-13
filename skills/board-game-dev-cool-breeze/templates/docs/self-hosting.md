# Caddy and tmux hosting

Copy `self_host.py`, `tools/heavy.py`, `tools/project.json` and this document
into the game. Add `.self-host/` to the project's gitignore before running.
Install Go, Node, pnpm, tmux and Caddy on the host; no Docker or root command
is used. The Makefile's exported `GOTOOLCHAIN` is the single pin source; `self_host.py`
reads it, with an explicit exact-version environment override when needed. Commit `pnpm-lock.yaml` at the project root.

Adapt `hosting` in `tools/project.json`: Go package, backend CLI arguments,
health path, source directories and static output. `hosting.static` chooses
`caddy` (default) or `embedded`. Arguments support `{server_port}`, `{origin}`,
`{static_dir}` and `{data_dir}`. The backend must bind loopback and return HTTP
200 from its health endpoint. Configure SvelteKit adapter-static with
`fallback: '200.html'`; the client owns page navigation, Go owns room state.
Configure Vite's `/ws`, `/api` and `/health` proxy from `BGD_SERVER`, including
WebSocket forwarding. This template rebuilds Go when entering development;
restart `dev-start` after backend edits. Client edits use Vite's hot reload.

Set `BGD_DEFAULT_DOMAIN`; the default is
`https://<project-name>.<BGD_DEFAULT_DOMAIN>`. `BGD_DEFAULT_HOST` overrides the
short project label. These variables never name a remote deployment machine.
Alternatively pass `--url http://your-intranet-name` or an HTTPS origin.
The URL is remembered in private `.self-host/config.json`. Configure DNS and
network access for that URL separately. Run on the actual serving host, so
port checks inspect the right machine. To release to another host without
compiling there, use `tools/ship.py` (below).

```sh
python3 self_host.py setup --url http://localhost
python3 self_host.py setup --url http://game.example.test --caddy-layout fragment
python3 self_host.py dev-start
python3 self_host.py status
python3 self_host.py redeploy
python3 self_host.py stop
python3 self_host.py start
```

`setup` and `redeploy` copy source to a private `.self-host/candidates/` tree,
install frozen dependencies there, build a candidate binary and static output,
and health-check the candidate on a free port before stopping either live mode.
The probe runs in its own tmux session with disposable data. Only a successful
candidate causes both modes to stop, the binary/static paths to swap, and the
new instance to start. A failed install, build or candidate check leaves the old
processes, binary and served static directory untouched. Previous files remain
beside the candidate for recovery; a partial file swap restores them. Candidate
sources/backups use disk space; track their retention in the private run ledger.

`start` serves the existing build; `dev-start` rebuilds Go and switches Caddy to
Vite. These two commands still stop production and development first. Use `dev-start` on a local development
machine unless the owner requests production. Uncommon component ports come
from project config, scan forward when occupied and persist after success.
`--strictPort` makes a Vite port race fail visibly. macOS Vite binds localhost.

With `hosting.static: "caddy"`, Caddy serves the static files and proxies only
backend routes. With `"embedded"`, Caddy proxies every production request to
Go, which serves the build itself. Both choices use Vite for development.
For Go embedding, optionally set `hosting.embed_dir` to the repo-relative
`go:embed` input directory and `hosting.server_build_args` to build flags
(such as an embed build tag). The candidate build copies its static output
there before compiling Go. The server can alternatively serve the directory
from `BGD_STATIC_DIR` or a `{static_dir}` CLI argument. Use `{data_dir}` or
`BGD_DATA_DIR` for storage: these point to disposable data during candidate
checks and `.self-host/data` when serving. Never hardcode a live database path
in candidate CLI flags. All source/build directories must be project-relative.

The health endpoint answers JSON such as `{"game": "<name>", "build": "<sha>"}`.
`hosting.health_build_key` (`"build"` by default; remove it to skip the check)
names the field, and `hosting.server_build_args` passes the commit to the
binary: its `{build_sha}` placeholder is filled with
`--build-sha`, else `BGD_BUILD_SHA`, else the checkout's git HEAD (with
`-dirty` for uncommitted tracked edits). The SHA is read from the live checkout
before the copy, because the candidate tree has no `.git`; the candidate check
then refuses a binary that reports another build. The default
`["-ldflags", "-X main.build={build_sha}"]` sets a `build` string variable in
package `main`.

`tools/ship.py` builds once on this machine and releases to a small host:
`build` exports the committed HEAD with `git archive`, builds the static client
and cross-compiles the server into a bundle (`release.json`, `bin/<name>`,
`static/` and a `kit/` with this script and its config); `push` copies it over
ssh and rsync and runs `self_host.py redeploy --prebuilt <bundle>` there, which
stages the bundle as the candidate and compiles nothing; `verify` then requires
`<url>/health` to report the game and that build. `release` does all three.
The target comes from `--host`/`--dir`/`--url`, else `BGD_DEPLOY_HOST`,
`BGD_DEPLOY_DIR` and the URL derived from `BGD_DEFAULT_DOMAIN`, else the
gitignored `.self-host/deploy.json`, so no target detail enters git. Use
`push --dry-run` to print the commands first.

Build isolation and an HTTP health probe do not implement application-specific
stored-game compatibility scans, stopped-writer backups, migrations or automatic
service rollback after a startup failure. Add those for the game's durable-data
contract before claiming production upgrade safety. This template preserves
previous files, cleans failed new processes and reports startup failure.

Two Caddy layouts are supported via `--caddy-layout inline|fragment` (and
`BGD_CADDY_LAYOUT`), defaulting to `inline` for backwards compatibility:

- `inline` (default): edits the game's marked block directly in `--caddyfile` /
  `BGD_CADDYFILE` (default `~/Caddyfile`). Passing `--caddy-sites` or
  `BGD_CADDY_SITES` is rejected unless `fragment` layout is active.
- `fragment`: keeps the top-level Caddyfile read-only (it may be a symlink to
  a tracked file) and edits only this game's marked block inside `--caddy-sites`
  / `BGD_CADDY_SITES` (default `~/.config/caddy/managed-sites/sites.caddy`).

Configuration precedence is CLI flag (`--caddy-layout`, `--caddyfile`,
`--caddy-sites`), then environment (`BGD_CADDY_LAYOUT`, `BGD_CADDYFILE`,
`BGD_CADDY_SITES`), then saved `.self-host/config.json`, then built-in defaults.
Chosen layout and paths persist in `.self-host/config.json` across restarts.

Fragment mode requires an existing top-level Caddyfile importing the fragment
once at top level via an absolute path or a `{$VAR}` path whose variables
resolve cleanly in the caller's environment, such as
`import {$HOME}/.config/caddy/managed-sites/*.caddy` when caller and Caddy
share `HOME`, which safely matches zero files initially and ignores `.lock`,
`.before`, and `.candidate` files. Relative imports, unresolved `{$VAR}`
placeholders or wrong-environment matches in top-level `import` lines,
duplicate imports, unsafe globs matching lock/backup files, markers in
top-level or sibling imported files, symlinked fragments, and fragments
resolving to the top-level file are refused before any write; `{$VAR}`
placeholders in service configuration (global options or site blocks) still
expand solely inside Caddy.

The rendered block
has an explicit redirect from the opposite scheme to the chosen URL. For a
custom URL port, the opposite scheme uses its normal port. HTTPS needs working
certificate provisioning, or a locally trusted intranet certificate. Plain
HTTP requires neither and the clipboard helper works there too.

Cooperating `self_host.py` callers acquire advisory `flock` locks in sorted
canonical path order under a private per-user lock directory
(`BGD_CADDY_LOCK_DIR`, `XDG_STATE_HOME`, or
`~/.local/state/bgd-self-host/caddy-locks`, `0700`), unifying inline,
fragment, symlink-alias, and multi-directory callers on the same canonical
top-level Caddyfile lock while allowing a read-only top-level directory in
fragment mode (inline mode also takes `<Caddyfile>.lock` for legacy callers).
Uncoordinated external editors do not hold these locks, so before mutating the
target the script captures baseline source stamps (inode, mode, content digest,
and imported file membership) before running baseline `/adapt`, verifies them
again before atomic non-symlink replacement of the target, and rechecks all
source files (plus target identity) after candidate `/adapt` and immediately
before `/load` (and across `caddy validate` when Caddy is stopped). A running
Caddy adapts the pre-mutation top-level configuration using its own
environment BEFORE mutating the fragment and proves running JSON matches that
baseline. After editing the target, fragment mode verifies the game's routes
in the adapted JSON before `/load`. On source or target drift during
adaptation, `apply_caddy` aborts before `/load` and restores only an unchanged
target, preserving external edits. On a rejected `/load` or an uncertain reply
confirmed still on `old`, the script restores only its exact owned bytes and
verifies running JSON matches the baseline again; an `unknown` outcome or
external edit preserves candidate/before backups in `.self-host/` without blind
overwrites. A missing or mismatched config never replaces another Caddy's sites.
A new Caddy starts in `<project>-caddy` tmux; an existing shared Caddy stays in
its owner's session. The template requires a local TCP admin listener. It leaves
shared Caddy running on `stop`, while stopping this game's backend and client
development processes.

Every managed process uses kill-session followed by `tmux new -d -s`, with
explicit `-e VAR=value` for present proxy and runtime variables. Proxy settings
are optional and never stored in config or logs. Logs are `.self-host/*.log`.
The final URL prints only after components and Caddy are ready. No remote
target, credential, hostname or proxy address belongs in committed files.

After finishing and committing work, update the adopted game's local/dev
instance inside tmux session `<repo-name>-setup`, wait 120 seconds, then inspect
its logs. Use `python3 self_host.py dev-start` for a local development instance;
use `redeploy` for a local built instance. Confirm the remembered URL belongs
to that local/dev instance. Production redeployment requires deployment authority
explicitly granted by the owner; this post-commit rule does not grant it.
Keep the setup session distinct from component sessions. Do not deploy while
testing the template or from an isolated worker checkout.

All assets and fonts must be local, all changing URLs content-hashed by the
build/index generator. No remote CDN, captcha or external font dependency.
Apply one selected theme pack at a time; a dark pack is an explicit theme
choice, never an OS-triggered mode switch.

Standalone tests: `python3 -m unittest`. They mock subprocesses and Caddy and
never edit the user's Caddyfile or start a service. Actual deployment remains
an adoption check on the configured host.
