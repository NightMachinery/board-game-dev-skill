// Standalone, no npm install. ART_INTEGRATION=1 additionally checks native codecs.
import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
const scratch = await fs.mkdtemp(path.join(os.tmpdir(), 'bgd-art-test-'));
process.env.BGD_ART_ROOT = scratch;
process.env.BGD_RUN_DIR = path.join(scratch, 'private');
const { writeJSON, paths, themeGraph, subjectsFor, hash, project, checkKindRatios, imageProvenance } = await import('./lib.mjs');
const { buildIndex } = await import('./index.mjs');
test.after(() => fs.rm(scratch, { recursive: true, force: true }));
async function theme(id, inherits = [], extras = {}) {
  await writeJSON(path.join(paths(id).dir, 'theme.json'), { id, name: id, mode: 'light', inherits,
    tokens: { colours: { paper: '#fff' } }, artDirection: 'style.md', ...extras });
  await fs.writeFile(path.join(paths(id).dir, 'style.md'), '## Style prefix (verbatim)\n> Paint clearly.\n\n## Kind templates\n**card**: "{subject} in {accent}."\n');
}
async function asset(themeId, id, content) {
  const bytes = Buffer.from(content), file = `${id}@main.avif`;
  await fs.mkdir(path.dirname(path.join(paths(themeId).shipped, file)), { recursive: true });
  await fs.writeFile(path.join(paths(themeId).shipped, file), bytes);
  await writeJSON(paths(themeId).manifest, { theme: themeId, assets: { [id]: { status: 'approved',
    outputs: [{ file, size: 'main', w: 8, h: 8, hash: hash(bytes).slice(0, 12) }] } } });
}
await writeJSON(path.join(scratch, 'art/subjects.json'), { 'card/sample': { subject: 'a tree' }, 'card/missing': { subject: 'a bridge' } });
test('first parent wins, child overrides, missing asset is a placeholder', async () => {
  await theme('first'); await theme('second'); await theme('child', ['first', 'second'], { mode: 'dark' });
  await asset('first', 'card/sample', 'first'); await asset('second', 'card/sample', 'second');
  const index = await buildIndex('child');
  assert.equal(index.mode, 'dark'); assert.equal(index.assets['card/sample'].sourceTheme, 'first');
  assert.equal(index.assets['card/missing'], null);
  assert.match(index.assets['card/sample'].sizes.main.url, /^\/art\/first\/.*\?v=[a-f0-9]{12}$/);
  await asset('child', 'card/sample', 'own');
  assert.equal((await buildIndex('child')).assets['card/sample'].sourceTheme, 'child');
  assert.equal((await buildIndex('second')).assets['card/sample'].sourceTheme, 'second');
});
test('inherited subjects override the game in parent order; child wins', async () => {
  await theme('subjects-first'); await theme('subjects-second'); await theme('subjects-child', ['subjects-first', 'subjects-second']);
  await writeJSON(path.join(paths('subjects-first').dir, 'subjects.json'), { 'card/sample': { subject: 'first parent' } });
  await writeJSON(path.join(paths('subjects-second').dir, 'subjects.json'), { 'card/sample': { subject: 'second parent' } });
  let subjects = await subjectsFor(await themeGraph('subjects-child'));
  assert.equal(subjects['card/sample'].subject, 'first parent'); assert.equal(subjects['card/missing'].subject, 'a bridge');
  await writeJSON(path.join(paths('subjects-child').dir, 'subjects.json'), { 'card/sample': { subject: 'child' } });
  subjects = await subjectsFor(await themeGraph('subjects-child')); assert.equal(subjects['card/sample'].subject, 'child');
});
test('cycle refusal and invalid mode/path', async () => {
  await theme('cycle-a', ['cycle-b']); await theme('cycle-b', ['cycle-a']);
  await assert.rejects(buildIndex('cycle-a'), /cycle/);
  await theme('bad-mode', [], { mode: 'auto' }); await assert.rejects(buildIndex('bad-mode'), /invalid theme/);
  await theme('bad-path', [], { artDirection: '../style.md' }); await assert.rejects(buildIndex('bad-path'), /inside its theme/);
});
test('indices reject changed shipped bytes and omit unapproved own attempts', async () => {
  await theme('tampered'); await asset('tampered', 'card/sample', 'original');
  await fs.writeFile(path.join(paths('tampered').shipped, 'card/sample@main.avif'), 'changed');
  await assert.rejects(buildIndex('tampered'), /changed/);
  await theme('unreviewed', ['second']);
  await writeJSON(paths('unreviewed').manifest, { theme: 'unreviewed', assets: { 'card/sample': { status: 'generated' } } });
  assert.equal((await buildIndex('unreviewed')).assets['card/sample'].sourceTheme, 'second');
});
test('native lossless processing and approval gate', { skip: !process.env.ART_INTEGRATION }, async () => {
  await theme('codec');
  // A tiny inert generated PNG, never an image-generation call.
  const raw = path.join(paths('codec').raw, 'card/sample/1.png');
  await fs.mkdir(path.dirname(raw), { recursive: true });
  execFileSync('magick', ['-size', '24x16', 'xc:#3c6a46', raw]);
  const spec = { gen: '24x16', sizes: [{ name: 'main', w: 12, h: 8, budget: 20000 }] };
  const a = { id: 'card/sample', status: 'generated', attempt: 1, fingerprint: 'fixture', spec };
  await writeJSON(paths('codec').manifest, { theme: 'codec', assets: { 'card/sample': a } });
  const call = (script, ...args) => execFileSync(process.execPath, [new URL(script, import.meta.url).pathname, '--theme', 'codec', ...args], { env: process.env, encoding: 'utf8' });
  assert.throws(() => call('process.mjs', '--id', 'card/sample'), /shipping requires/);
  const review = path.join(scratch, 'review.json');
  await writeJSON(review, [{ id: 'card/sample', attempt: 1, status: 'approved', fingerprint: 'fixture', reviewer: 'reviewer', reasons: 'Shape checked.' }]);
  call('apply-review.mjs', '--review', review); call('process.mjs', '--id', 'card/sample');
  assert.equal((await buildIndex('codec')).assets['card/sample'].sourceTheme, 'codec');
  call('gate.mjs');
});

test('alpha kinds keep transparency through processing', { skip: !process.env.ART_INTEGRATION }, async () => {
  await theme('alpha');
  const raw = path.join(paths('alpha').raw, 'city/sample/1.png');
  await fs.mkdir(path.dirname(raw), { recursive: true });
  execFileSync('magick', ['-size', '32x32', 'xc:none', '-fill', '#3c6a46', '-draw', 'circle 16,16 16,4', raw]);
  const spec = { gen: '32x32', alpha: true, sizes: [{ name: 'main', w: 16, h: 16, budget: 20000 }] };
  const a = { id: 'city/sample', status: 'generated', attempt: 1, fingerprint: 'fixture', spec };
  await writeJSON(paths('alpha').manifest, { theme: 'alpha', assets: { 'city/sample': a } });
  const call = (script, ...args) => execFileSync(process.execPath, [new URL(script, import.meta.url).pathname, '--theme', 'alpha', ...args], { env: process.env, encoding: 'utf8' });
  const review = path.join(scratch, 'review-alpha.json');
  await writeJSON(review, [{ id: 'city/sample', attempt: 1, status: 'approved', fingerprint: 'fixture', reviewer: 'reviewer', reasons: 'Shape checked.' }]);
  call('apply-review.mjs', '--review', review); call('process.mjs', '--id', 'city/sample');
  const decoded = path.join(scratch, 'alpha-decoded.png');
  execFileSync('avifdec', [path.join(paths('alpha').shipped, 'city/sample@main.avif'), decoded]);
  assert.equal(execFileSync('magick', [decoded, '-format', '%[opaque]', 'info:'], { encoding: 'utf8' }).trim(), 'False');
});

test('generation reuses review amendments unless the command overrides them', async () => {
  await theme('amended');
  await writeJSON(paths('amended').manifest, { theme: 'amended', assets: { 'card/sample': {
    subject: 'one tree', spec: { gen: '1536x1024' }, status: 'rejected', promptAmend: 'recorded correction'
  } } });
  const call = (...args) => execFileSync(process.execPath, [new URL('generate.mjs', import.meta.url).pathname,
    '--theme', 'amended', '--id', 'card/sample', '--dry-run', ...args], { env: process.env, encoding: 'utf8' });
  assert.match(call(), /recorded correction/);
  const overridden = call('--amend', 'new correction');
  assert.match(overridden, /new correction/); assert.doesNotMatch(overridden, /recorded correction/);
  assert.doesNotMatch(call('--amend', ''), /recorded correction/);
});

// Inert sentinel proves a custom guard namespace does not re-enter heavy.py.
// The approved asset refuses generation before any model binary can run.
test('generation honors the configured inherited codex lane', async () => {
  await theme('guard-prefix');
  await writeJSON(paths('guard-prefix').manifest, { theme: 'guard-prefix', assets: {
    'card/sample': { status: 'approved' }
  } });
  const settings = path.join(scratch, 'guard-config.json');
  await writeJSON(settings, { ...project, env_prefix: 'EXISTING_' });
  await fs.mkdir(path.join(scratch, 'tools'), { recursive: true });
  await fs.writeFile(path.join(scratch, 'tools/heavy.py'), 'print("unexpected guard reexec")\nraise SystemExit(17)\n');
  const result = spawnSync(process.execPath, [new URL('generate.mjs', import.meta.url).pathname,
    '--theme', 'guard-prefix', '--id', 'card/sample'], { encoding: 'utf8', timeout: 5000,
    env: { ...process.env, BGD_PROJECT_CONFIG: settings, EXISTING_HEAVY_KIND: 'codex', CODEX_BIN: '/no-model-call' } });
  assert.equal(result.status, 1, result.stderr);
  assert.match(result.stderr, /approved art cannot be regenerated/);
  assert.doesNotMatch(result.stdout, /unexpected guard reexec/);
});

test('each shipped size keeps its kind generation ratio', () => {
  checkKindRatios(project.art.kinds);  // The template's own kinds pass.
  checkKindRatios({ card: { gen: '1536x1024', sizes: [{ name: 'main', w: 480, h: 320 }] } });
  assert.throws(() => checkKindRatios({ card: { gen: '1536x1024', sizes: [{ name: 'main', w: 480, h: 360 }] } }),
    /card: size main \(480x360\) does not have the 1536x1024 generation ratio/);
  assert.throws(() => checkKindRatios({ card: { gen: 'square', sizes: [] } }), /gen must be WIDTHxHEIGHT/);
});

test('provenance names the generator and labels an unconfirmed model as a guess', () => {
  assert.deepEqual(imageProvenance({}), { generator: 'codex image_gen', model: 'unknown', modelConfirmed: false });
  assert.deepEqual(imageProvenance({ generator: { name: 'other', model: 'm-1' } }),
    { generator: 'other', model: 'm-1', modelConfirmed: false });
  assert.equal(imageProvenance({ generator: { model: 'm-1', model_confirmed: true } }).modelConfirmed, true);
  assert.equal(imageProvenance({ generator: { model_confirmed: true } }).modelConfirmed, false);
});
