'use strict';

// Zero third-party Node dependencies. Desktop supplies Node; uv is explicitly chosen.
const fs = require('node:fs');
const path = require('node:path');
const childProcess = require('node:child_process');
const { StringDecoder } = require('node:string_decoder');

const UV_COMMAND = 'winget install --id astral-sh.uv -e';
const UV_INSTALL = 'Öffne im Startmenü «Windows PowerShell» und führe diesen Befehl aus:\n' + UV_COMMAND + '\n'
  + 'Schalte danach die Erweiterung «Citavi Bridge» in den Einstellungen von Claude Desktop aus und wieder ein. In Citavi wurde nichts geändert.';
const UV_MISSING = 'Die Citavi Bridge kann noch nicht starten, weil das kostenlose Hilfsprogramm «uv» fehlt. ' + UV_INSTALL;
const UV_WRONG_PATH = 'Die Citavi Bridge kann noch nicht starten, weil im Feld «Pfad zu uv.exe (optional)» kein vorhandenes Programm steht. '
  + 'Leere das Feld in den Einstellungen der Erweiterung. Falls «uv» noch fehlt, installiere es. ' + UV_INSTALL;

const OUTER_BIDI_RE = /^[\s\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]+|[\s\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]+$/g;
const ANY_BIDI_RE = /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/;

function stripBidiControls(value) {
  if (typeof value !== 'string') return value;
  const cleaned = value.replace(OUTER_BIDI_RE, '');
  if (ANY_BIDI_RE.test(cleaned)) {
    throw new Error('Eine Einstellung der Erweiterung enthält unsichtbare Steuerzeichen (Unicode-Bidi). Gib den Wert neu von Hand ein.');
  }
  return cleaned;
}

function isExistingFile(candidate) {
  try {
    return fs.statSync(candidate).isFile();
  } catch (_) {
    return false;
  }
}

function findUvInPath(env = process.env) {
  const pathValue = env.PATH || env.Path || '';
  const names = process.platform === 'win32' ? ['uv.exe', 'uv'] : ['uv'];
  for (const rawDir of pathValue.split(path.delimiter)) {
    const dir = rawDir.trim().replace(/^"(.*)"$/, '$1');
    if (!dir) continue;
    for (const name of names) {
      const candidate = path.join(dir, name);
      if (isExistingFile(candidate)) return candidate;
    }
  }
  // Claude Desktop's packaged PATH on Windows frequently omits per-user WinGet / Astral
  // install locations. Fall back to standard per-user uv directories derived from env.
  const fallbackCandidates = [];
  if (process.platform === 'win32') {
    if (env.LOCALAPPDATA) {
      fallbackCandidates.push(
        path.join(env.LOCALAPPDATA, 'Microsoft', 'WinGet', 'Links', 'uv.exe'),
        path.join(env.LOCALAPPDATA, 'Programs', 'uv', 'uv.exe'),
        path.join(env.LOCALAPPDATA, 'Programs', 'Python', 'Python312', 'Scripts', 'uv.exe'),
      );
      const wingetPkgs = path.join(env.LOCALAPPDATA, 'Microsoft', 'WinGet', 'Packages');
      try {
        for (const entry of fs.readdirSync(wingetPkgs, { withFileTypes: true })) {
          if (!entry.isDirectory() || !/^astral-sh\.uv_/i.test(entry.name)) continue;
          const pkgDir = path.join(wingetPkgs, entry.name);
          fallbackCandidates.push(path.join(pkgDir, 'uv.exe'));
          try {
            for (const nested of fs.readdirSync(pkgDir, { withFileTypes: true })) {
              if (nested.isDirectory()) {
                fallbackCandidates.push(path.join(pkgDir, nested.name, 'uv.exe'));
              }
            }
          } catch (_) { /* ignore unreadable package subdir */ }
        }
      } catch (_) { /* WinGet Packages directory absent */ }
    }
    if (env.USERPROFILE) {
      fallbackCandidates.push(
        path.join(env.USERPROFILE, '.local', 'bin', 'uv.exe'),
        path.join(env.USERPROFILE, '.cargo', 'bin', 'uv.exe'),
      );
    }
    if (env.APPDATA) {
      fallbackCandidates.push(path.join(env.APPDATA, 'Python', 'Scripts', 'uv.exe'));
    }
  } else if (env.HOME) {
    fallbackCandidates.push(
      path.join(env.HOME, '.local', 'bin', 'uv'),
      path.join(env.HOME, '.cargo', 'bin', 'uv'),
    );
  }
  for (const candidate of fallbackCandidates) {
    if (isExistingFile(candidate)) return candidate;
  }
  return null;
}

function isDirectEntryPoint(
  mainModule = require.main,
  currentModule = module,
  argv1 = process.argv[1],
  currentFile = __filename,
) {
  if (mainModule === currentModule) return true;
  // Claude Desktop's built-in Node UtilityProcess runner (nodeHost.js) sets
  // process.argv = ['node.exe', entryPoint, ...args] and loads entryPoint via
  // dynamic import(), so require.main points to nodeHost.js rather than module.
  if (typeof argv1 === 'string' && argv1) {
    try {
      const samePath = (a, b) => (
        process.platform === 'win32'
          ? a.toLowerCase() === b.toLowerCase()
          : a === b
      );
      if (samePath(path.resolve(argv1), path.resolve(currentFile))) return true;
      if (samePath(fs.realpathSync(argv1), fs.realpathSync(currentFile))) return true;
    } catch (_) { /* ignore non-file argv1 */ }
  }
  return false;
}

function uvNotFound(message) {
  return Object.assign(new Error(message), { code: 'uv-not-found' });
}

function argumentsFor(argv, root, env = process.env) {
  const values = new Map();
  let index = 0;
  while (index < argv.length) {
    const name = argv[index];
    if (!['--uv', '--connection-dir', '--toolsets'].includes(name) || values.has(name)) {
      throw new Error('Der Startaufruf ist ungültig. Erlaubt sind --connection-dir, --uv und --toolsets, jede Angabe nur einmal.');
    }
    const rawNext = argv[index + 1];
    const next = typeof rawNext === 'string' ? stripBidiControls(rawNext) : rawNext;
    if (name === '--uv' && (next === undefined || next === '' || next === '${user_config.uv_path}' || next.startsWith('--'))) {
      values.set('--uv', '');
      index += (next === '' || next === '${user_config.uv_path}') ? 2 : 1;
      continue;
    }
    if (name === '--toolsets' && (next === undefined || next === '' || next === '${user_config.toolsets}' || next.startsWith('--'))) {
      values.set('--toolsets', '');
      index += (next === '' || next === '${user_config.toolsets}') ? 2 : 1;
      continue;
    }
    if (!next) {
      throw new Error('Im Startaufruf fehlt der Wert für ' + name + '.');
    }
    values.set(name, next);
    index += 2;
  }
  const connection = values.get('--connection-dir');
  if (!connection) throw new Error('Der Verbindungsordner fehlt. Wähle ihn in den Einstellungen der Erweiterung.');
  if (!path.isAbsolute(connection)) throw new Error('Der Verbindungsordner braucht einen vollständigen Pfad. Wähle ihn in den Einstellungen der Erweiterung neu.');
  if (!fs.statSync(connection, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error('Der Verbindungsordner ist nicht vorhanden. Wähle ihn in den Einstellungen der Erweiterung neu.');
  }
  let uv = values.get('--uv') || '';
  if (uv) {
    if (!path.isAbsolute(uv) || !isExistingFile(uv)) throw uvNotFound(UV_WRONG_PATH);
  } else {
    uv = findUvInPath(env);
    if (!uv) throw uvNotFound(UV_MISSING);
  }
  const adapter = path.join(root, 'host_adapter.py');
  if (!isExistingFile(adapter)) throw new Error('Die Erweiterung ist unvollständig, host_adapter.py fehlt. Installiere sie neu.');
  const result = {
    executable: uv,
    connection,
    args: ['run', '--locked', '--python', '3.12', '--python-preference', 'only-managed', '--project', root, 'python', '-B', adapter, '--connection-dir', connection],
  };
  const toolsets = (values.get('--toolsets') || '').trim();
  if (toolsets) {
    result.toolsets = toolsets;
  }
  return result;
}

function fastPythonFor(root, connection) {
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'kit-files.json'), 'utf8'));
    const kitId = typeof manifest.kit_id === 'string' ? manifest.kit_id.trim() : '';
    if (!/^[0-9a-f]{64}$/.test(kitId)) return null;
    const venvDir = path.join(connection, 'Desktop-Python');
    const stamp = fs.readFileSync(path.join(venvDir, '.citavi-kit-id'), 'utf8').trim();
    if (stamp !== kitId) return null;
    const cfg = fs.readFileSync(path.join(venvDir, 'pyvenv.cfg'), 'utf8');
    if (cfg.toLowerCase().includes('codex-runtimes')) return null;
    if (!/^version(?:_info)?\s*=\s*3\.12(?:\.\d+)?\s*$/m.test(cfg)) return null;
    const py = process.platform === 'win32'
      ? path.join(venvDir, 'Scripts', 'python.exe')
      : path.join(venvDir, 'bin', 'python');
    if (!fs.statSync(py).isFile()) return null;
    return py;
  } catch (_) {
    return null;
  }
}

// Without uv no Python server can start. This minimal MCP server knows only setup_status and says what to do.
function serveUvHelp(text, input = process.stdin, output = process.stdout) {
  const answer = (method, params) => {
    if (method === 'initialize') {
      return {
        protocolVersion: typeof params?.protocolVersion === 'string' ? params.protocolVersion : '2025-06-18',
        capabilities: { tools: {} },
        serverInfo: { name: 'citavi-bridge-setup', version: '1' },
        instructions: 'Rufe setup_status auf und gib der Person Text und Befehl daraus auf Deutsch weiter. ' + text,
      };
    }
    if (method === 'ping') return {};
    if (method === 'tools/list') {
      return { tools: [{
        name: 'setup_status',
        description: 'Zeigt, was der Citavi Bridge zum Start noch fehlt. Ändert nichts.',
        inputSchema: { type: 'object', properties: {} },
        annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
      }] };
    }
    if (method === 'tools/call' && params?.name === 'setup_status') {
      return {
        content: [{ type: 'text', text }],
        structuredContent: {
          control: { outcome: 'success', setup_mode: true, setup_state: 'uv_missing', code: 'uv-not-found', hint: text },
          data: { install_command: UV_COMMAND },
        },
      };
    }
    return undefined;
  };
  const decoder = new StringDecoder('utf8');
  let pending = '';
  input.on('data', (chunk) => {
    const lines = (pending + decoder.write(chunk)).split('\n');
    pending = lines.pop();
    for (const line of lines) {
      let message;
      try { message = JSON.parse(line); } catch (_) { continue; }
      if (typeof message?.method !== 'string' || message.id === undefined) continue; // notification or reply
      const result = answer(message.method, message.params);
      output.write(JSON.stringify({
        jsonrpc: '2.0',
        id: message.id,
        ...(result ? { result } : { error: { code: -32601, message: 'Zuerst fehlt noch «uv». Rufe setup_status auf.' } }),
      }) + '\n');
    }
  });
  for (const event of ['end', 'close']) {
    input.on(event, () => { if (process.parentPort !== undefined) setImmediate(() => process.exit(0)); });
  }
  input.resume?.();
}

function launch(argv = process.argv.slice(2), root = path.dirname(__dirname), spawn = childProcess.spawn) {
  const invocation = argumentsFor(argv, root, process.env);
  const env = {};
  // Inherit operating-system/runtime locations, not unrelated account secrets.
  const names = [
    'PATH', 'Path', 'PATHEXT', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC',
    'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP',
    'UV_PYTHON_INSTALL_DIR', 'UV_PYTHON', 'UV_OFFLINE',
    'CITAVI_MCP_TOOLSETS',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'UV_NATIVE_TLS',
  ];
  for (const name of names) if (Object.hasOwn(process.env, name)) env[name] = process.env[name];
  if (invocation.toolsets) {
    env.CITAVI_MCP_TOOLSETS = invocation.toolsets;
  }
  env.CITAVI_MCP_ALLOW_SETUP = '1';
  env.CITAVI_UV_EXECUTABLE = invocation.executable;
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.PYTHONUTF8 = '1';
  env.UV_PROJECT_ENVIRONMENT = path.join(invocation.connection, 'Desktop-Python');
  // Use connection-local uv cache when already pre-populated (offline kits); on brand-new
  // empty folders let uv reuse the user's warm cache instead of re-downloading all wheels.
  const connCache = path.join(invocation.connection, 'Cache', 'uv');
  if (fs.existsSync(connCache)) {
    env.UV_CACHE_DIR = connCache;
  } else if (Object.hasOwn(process.env, 'UV_CACHE_DIR')) {
    env.UV_CACHE_DIR = process.env.UV_CACHE_DIR;
  }
  const fastPy = fastPythonFor(root, invocation.connection);
  const adapter = path.join(root, 'host_adapter.py');
  const execPath = fastPy || invocation.executable;
  const execArgs = fastPy
    ? ['-B', adapter, '--connection-dir', invocation.connection]
    : invocation.args;
  // Use explicit pipes + direct write forwarding instead of stdio:'inherit' or Stream.pipe
  // so Electron UtilityProcess (Claude Desktop's nodeHost.js, where process.stdin is a
  // MessagePort-backed Readable proxy and process.stdout.write / process.stderr.write are
  // patched functions) forwards JSON-RPC messages and stderr logs reliably.
  const child = spawn(execPath, execArgs, {
    cwd: root, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'], env,
  });
  const onStdinData = (chunk) => {
    if (child.stdin && !child.stdin.destroyed) {
      try { child.stdin.write(chunk); } catch (_) { /* child exited */ }
    }
  };
  const onStdinEnd = () => {
    if (child.stdin && !child.stdin.destroyed) {
      try { child.stdin.end(); } catch (_) { /* child exited */ }
    }
  };
  const detachStdin = () => {
    try { process.stdin.removeListener('data', onStdinData); } catch (_) {}
    try { process.stdin.removeListener('end', onStdinEnd); } catch (_) {}
    try { process.stdin.removeListener('close', onStdinEnd); } catch (_) {}
    try { process.stdin.pause(); } catch (_) {}
  };
  let finished = false;
  const finishProcess = (code) => {
    if (finished) return;
    finished = true;
    detachStdin();
    process.exitCode = code;
    if (process.parentPort !== undefined) {
      setImmediate(() => process.exit(code));
    }
  };
  if (child.stdin) {
    child.stdin.on('error', () => { /* child exited before stdin closed */ });
    process.stdin.on('data', onStdinData);
    process.stdin.on('end', onStdinEnd);
    process.stdin.on('close', onStdinEnd);
    if (typeof process.stdin.resume === 'function') process.stdin.resume();
  }
  if (child.stdout) {
    child.stdout.on('data', (chunk) => {
      process.stdout.write(chunk);
    });
  }
  if (child.stderr) {
    child.stderr.on('data', (chunk) => {
      process.stderr.write(chunk);
    });
  }
  child.on('error', () => {
    console.error('Citavi Bridge: «uv» liess sich nicht starten. Prüfe in den Einstellungen der Erweiterung das Feld «Pfad zu uv.exe (optional)».');
    finishProcess(2);
  });
  // Wait for 'close' (not 'exit') so child stdout/stderr pipes are completely drained
  // before detaching or exiting Electron UtilityProcess.
  child.on('close', (code) => {
    finishProcess(Number.isInteger(code) ? code : 1);
  });
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => { try { child.kill(signal); } catch (_) { /* owned child already stopped */ } });
  }
  return child;
}

if (isDirectEntryPoint()) {
  try { launch(); }
  catch (err) {
    console.error('Citavi Bridge: ' + (err && err.message ? err.message : 'Die Einstellungen sind ungültig oder Dateien der Erweiterung fehlen.'));
    if (err && err.code === 'uv-not-found') {
      serveUvHelp(err.message);
    } else {
      process.exitCode = 2;
      if (process.parentPort !== undefined) {
        setImmediate(() => process.exit(2));
      }
    }
  }
}

module.exports = { argumentsFor, findUvInPath, isDirectEntryPoint, launch, stripBidiControls };
