'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const { argumentsFor, findUvInPath, isDirectEntryPoint, launch, stripBidiControls } = require('./launch.cjs');

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'Citavi Brücke '));
const connection = path.join(root, 'connection with spaces');
const uv = path.join(root, 'uv executable.exe');
fs.mkdirSync(connection);
fs.writeFileSync(uv, 'fixture');
fs.writeFileSync(path.join(root, 'host_adapter.py'), '# generic');
process.on('exit', () => {
  const parent = path.resolve(os.tmpdir());
  const target = path.resolve(root);
  assert.equal(path.dirname(target), parent);
  assert.ok(path.basename(target).startsWith('Citavi Brücke '));
  fs.rmSync(target, { recursive: true, force: true });
});
const argv = ['--uv', uv, '--connection-dir', connection];

test('locked uv argument array preserves Unicode and spaces', () => {
  assert.deepEqual(argumentsFor(argv, root), {
    executable: uv,
    connection,
    args: ['run', '--locked', '--python', '3.12', '--python-preference', 'only-managed', '--project', root, 'python', '-B', path.join(root, 'host_adapter.py'), '--connection-dir', connection],
  });
});
test('optional uv_path falls back to PATH when omitted or empty, and errors clearly if absent', () => {
  const pathDir = path.join(root, 'bin');
  fs.mkdirSync(pathDir);
  const pathUv = path.join(pathDir, process.platform === 'win32' ? 'uv.exe' : 'uv');
  fs.writeFileSync(pathUv, 'fixture');
  const withUvEnv = { PATH: pathDir };
  for (const candidateArgs of [
    ['--connection-dir', connection],
    ['--uv', '', '--connection-dir', connection],
    ['--uv', '${user_config.uv_path}', '--connection-dir', connection],
  ]) {
    const resolved = argumentsFor(candidateArgs, root, withUvEnv);
    assert.equal(resolved.executable, pathUv);
    assert.equal(resolved.connection, connection);
  }
  assert.throws(() => argumentsFor(['--connection-dir', connection], root, { PATH: '' }), /uv executable not found in PATH/);
});
test('rejects missing, duplicated, unknown, relative and wrong-kind paths', () => {
  for (const args of [[], ['--uv', uv], [...argv, '--uv', uv], [...argv, '--extra', 'x'], ['--uv', 'relative', '--connection-dir', connection], ['--uv', connection, '--connection-dir', connection], ['--uv', uv, '--connection-dir', uv]]) {
    assert.throws(() => argumentsFor(args, root));
  }
});
test('spawns only selected executable without shell, with isolated environment', () => {
  process.env.CITAVI_TEST_SECRET = 'never pass';
  process.env.UV_PROJECT_ENVIRONMENT = 'unrelated';
  let call;
  const child = new EventEmitter();
  child.kill = () => {};
  const listeners = ['SIGINT', 'SIGTERM'].map(signal => [signal, process.listeners(signal)]);
  const connCache = path.join(connection, 'Cache', 'uv');
  fs.mkdirSync(connCache, { recursive: true });
  assert.equal(launch(argv, root, (...args) => { call = args; return child; }), child);
  assert.equal(call[0], uv);
  assert.equal(call[2].shell, false);
  assert.equal(call[2].windowsHide, true);
  assert.deepEqual(call[2].stdio, ['pipe', 'pipe', 'pipe']);
  assert.equal(call[2].env.CITAVI_TEST_SECRET, undefined);
  assert.equal(call[2].env.UV_PROJECT_ENVIRONMENT, path.join(connection, 'Desktop-Python'));
  assert.equal(call[2].env.UV_CACHE_DIR, connCache);
  assert.equal(call[2].env.PYTHONUTF8, '1');
  assert.equal(call[2].env.CITAVI_MCP_ALLOW_SETUP, '1');
  assert.equal(call[2].env.CITAVI_UV_EXECUTABLE, uv);
  fs.rmSync(path.join(connection, 'Cache'), { recursive: true, force: true });
  for (const [signal, existing] of listeners) {
    for (const listener of process.listeners(signal)) if (!existing.includes(listener)) process.removeListener(signal, listener);
  }
  delete process.env.CITAVI_TEST_SECRET;
  delete process.env.UV_PROJECT_ENVIRONMENT;
});
test('fast-path launches Desktop-Python directly when kit_id stamp and Python 3.12 pyvenv.cfg match', () => {
  const kitId = 'a'.repeat(64);
  fs.writeFileSync(path.join(root, 'kit-files.json'), JSON.stringify({ schema: 1, kit_id: kitId, files: [] }));
  const venvDir = path.join(connection, 'Desktop-Python');
  const pyPath = process.platform === 'win32'
    ? path.join(venvDir, 'Scripts', 'python.exe')
    : path.join(venvDir, 'bin', 'python');
  fs.mkdirSync(path.dirname(pyPath), { recursive: true });
  fs.writeFileSync(pyPath, 'fixture');
  fs.writeFileSync(path.join(venvDir, 'pyvenv.cfg'), 'version = 3.12.15\n');
  fs.writeFileSync(path.join(venvDir, '.citavi-kit-id'), kitId + '\n');
  let call;
  const child = new EventEmitter();
  child.kill = () => {};
  const listeners = ['SIGINT', 'SIGTERM'].map(signal => [signal, process.listeners(signal)]);
  launch(argv, root, (...args) => { call = args; return child; });
  assert.equal(call[0], pyPath);
  assert.deepEqual(call[1], ['-B', path.join(root, 'host_adapter.py'), '--connection-dir', connection]);
  fs.rmSync(venvDir, { recursive: true, force: true });
  fs.rmSync(path.join(root, 'kit-files.json'), { force: true });
  for (const [signal, existing] of listeners) {
    for (const listener of process.listeners(signal)) if (!existing.includes(listener)) process.removeListener(signal, listener);
  }
});
test('optional --toolsets forwards user_config.toolsets and ignores empty/placeholder values', () => {
  assert.equal(argumentsFor([...argv, '--toolsets', ''], root).toolsets, undefined);
  assert.equal(argumentsFor([...argv, '--toolsets', '${user_config.toolsets}'], root).toolsets, undefined);
  assert.equal(argumentsFor([...argv, '--toolsets', 'all-readonly'], root).toolsets, 'all-readonly');
  let call;
  const child = new EventEmitter();
  child.kill = () => {};
  const listeners = ['SIGINT', 'SIGTERM'].map(signal => [signal, process.listeners(signal)]);
  launch([...argv, '--toolsets', 'all-readonly'], root, (...args) => { call = args; return child; });
  assert.equal(call[2].env.CITAVI_MCP_TOOLSETS, 'all-readonly');
  assert.equal(call[2].env.CITAVI_MCP_ALLOW_SETUP, '1');
  for (const [signal, existing] of listeners) {
    for (const listener of process.listeners(signal)) if (!existing.includes(listener)) process.removeListener(signal, listener);
  }
});
test('findUvInPath discovers WinGet and user-local uv when omitted from PATH', () => {
  if (process.platform === 'win32') {
    const fakeLocal = path.join(root, 'fake-localappdata');
    const wingetPkg = path.join(fakeLocal, 'Microsoft', 'WinGet', 'Packages', 'astral-sh.uv_Synthetic');
    fs.mkdirSync(wingetPkg, { recursive: true });
    const wingetUv = path.join(wingetPkg, 'uv.exe');
    fs.writeFileSync(wingetUv, 'fixture');
    assert.equal(findUvInPath({ PATH: '', LOCALAPPDATA: fakeLocal }), wingetUv);

    const fakeProfile = path.join(root, 'fake-profile');
    const localBin = path.join(fakeProfile, '.local', 'bin');
    fs.mkdirSync(localBin, { recursive: true });
    const profileUv = path.join(localBin, 'uv.exe');
    fs.writeFileSync(profileUv, 'fixture');
    assert.equal(findUvInPath({ PATH: '', USERPROFILE: fakeProfile }), profileUv);
  } else {
    const fakeHome = path.join(root, 'fake-home');
    const localBin = path.join(fakeHome, '.local', 'bin');
    fs.mkdirSync(localBin, { recursive: true });
    const homeUv = path.join(localBin, 'uv');
    fs.writeFileSync(homeUv, 'fixture');
    assert.equal(findUvInPath({ PATH: '', HOME: fakeHome }), homeUv);
  }
});
test('isDirectEntryPoint detects both direct CLI and Claude Desktop nodeHost dynamic import', () => {
  const launchFile = path.resolve(__dirname, 'launch.cjs');
  const fakeMain = { id: 'nodeHost.js' };
  const fakeCurrent = { id: launchFile };
  assert.equal(isDirectEntryPoint(fakeCurrent, fakeCurrent, 'other.cjs', launchFile), true);
  assert.equal(isDirectEntryPoint(fakeMain, fakeCurrent, launchFile, launchFile), true);
  assert.equal(isDirectEntryPoint(fakeMain, fakeCurrent, path.resolve(__dirname, 'test_launch.cjs'), launchFile), false);
});
test('launcher waits for child close (not exit) so stdout/stderr drain completely', () => {
  const child = new EventEmitter();
  child.kill = () => {};
  const listeners = ['SIGINT', 'SIGTERM'].map(signal => [signal, process.listeners(signal)]);
  const prevExitCode = process.exitCode;
  process.exitCode = undefined;
  launch(argv, root, () => child);
  child.emit('exit', 0);
  assert.equal(process.exitCode, undefined, 'must not finalize on exit before close');
  child.emit('close', 0);
  assert.equal(process.exitCode, 0);
  process.exitCode = prevExitCode;
  for (const [signal, existing] of listeners) {
    for (const listener of process.listeners(signal)) if (!existing.includes(listener)) process.removeListener(signal, listener);
  }
});
test('argumentsFor strips outer Unicode Bidi wrappers and rejects embedded Bidi controls', () => {
  assert.equal(stripBidiControls('\u2066C:\\Citavi\\Test\u2069'), 'C:\\Citavi\\Test');
  assert.equal(stripBidiControls('\u061cC:\\Citavi\\Test\u061c'), 'C:\\Citavi\\Test');
  assert.throws(() => stripBidiControls('C:\\Citavi\\\u2066Test'), /bidirectional/i);
  const wrappedConn = '\u2066' + connection + '\u2069';
  const wrappedUv = '\u2068' + uv + '\u2069';
  const wrappedTs = '\u2068all-readonly,write\u2069';
  const res = argumentsFor(['--uv', wrappedUv, '--connection-dir', wrappedConn, '--toolsets', wrappedTs], root);
  assert.equal(res.connection, connection);
  assert.equal(res.executable, uv);
  assert.equal(res.toolsets, 'all-readonly,write');
  assert.throws(
    () => argumentsFor(['--uv', uv, '--connection-dir', connection.slice(0, 3) + '\u2068' + connection.slice(3)], root),
    /bidirectional/i,
  );
});
