"""Real stdio transport with synthetic file responder; never starts a Claude app."""
import asyncio
from dataclasses import replace
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parent
ROOT=ROOT.parent if ROOT.name=='tests' else ROOT
KIT=ROOT/'kit' if (ROOT/'kit').is_dir() else ROOT
sys.path[:0]=[str(KIT/'src'),str(KIT/'tests'),str(ROOT)]
import host_adapter as host
import bootstrap
from fixtures import activate_fixture
spec=importlib.util.spec_from_file_location('portable_setup_integration',ROOT/'setup.py')
setup=importlib.util.module_from_spec(spec);spec.loader.exec_module(setup)
from fixtures import Fixture,RID
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION
from citavi_bridge_mcp.safety import BridgeError
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.types import Implementation


class PortableIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='cb-')
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name).resolve()

    def prepare(self):
        self.connection=self.base/'Verbindung ä'
        self.connection.mkdir()
        self.fixture=Fixture(self.base/'fake',cloud=True)
        self.addCleanup(self.fixture.close)
        for name in ('Sessions','Launches','Logs'):(self.connection/name).mkdir()
        bridge=self.connection/'bridge-data'
        self.fixture.bridge.rename(bridge)
        self.fixture.bridge=bridge;self.fixture.session=bridge/self.fixture.config.session
        self.fixture.config=replace(self.fixture.config,bridge_root=bridge,process_id=os.getpid(),implementation_version=BRIDGE_IMPLEMENTATION_VERSION)
        self.fixture.manifest.set('directory',str(self.fixture.session))
        self.fixture.manifest.set('processId',str(os.getpid()))
        self.fixture.manifest.set('implementationVersion',BRIDGE_IMPLEMENTATION_VERSION);self.fixture.write_manifest()
        c=self.fixture.config
        machine={'schema':1,'kit_id':host.kit_identity(KIT),'project_type':'DesktopCloud','read_only':True,
                 'project_name':c.project_name,'cloud_id':c.project_path[6:],'bridge_root':str(bridge),
                 'input_roots':[str(self.fixture.inputs)],'uv_executable':sys.executable}
        (self.connection/'machine.json').write_text(json.dumps(machine),encoding='utf-8')
        (self.connection/'Launches'/(c.session+'.xml')).write_bytes(ET.tostring(ET.Element('launch',
            session=c.session,project_key=c.project_key,process_id=str(c.process_id))))
        config=activate_fixture(bootstrap, self.connection,c.session,c.project_key,c.process_id,root=KIT)
        self.fixture.start()
        return config

    async def test_two_client_identities_real_stdio_and_audit(self):
        config=self.prepare()
        for name in ('synthetic-code-host','synthetic-desktop-host'):
            params=StdioServerParameters(command=sys.executable,
                 args=['-B',str(KIT/'host_adapter.py'),'--connection-dir',str(self.connection)],
                 env={'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(KIT/'src')})
            async with asyncio.timeout(25):
                async with Client(params,client_info=Implementation(name=name,version='fixture'),
                                  mode='legacy' if name=='synthetic-code-host' else 'auto') as client:
                    tools=await client.list_tools()
                    self.assertEqual({t.name for t in tools.tools},{'bridge_status','list_references','get_field','export_snapshot','plan_word_chapters','setup_status','setup_initialize','setup_update','setup_rebind'})
                    for tool,args in [('bridge_status',{}),('list_references',{'limit':2}),
                                      ('get_field',{'reference_id':RID,'field':'Title'})]:
                        reply=await client.call_tool(tool,args)
                        self.assertFalse(reply.is_error,reply)
                        self.assertFalse(reply.structured_content['control']['remoteVerified'])
                    rejected=await client.call_tool('get_field',{'reference_id':RID,'field':'GetType'})
                    self.assertTrue(rejected.is_error)
        logs=list((self.connection/'Logs'/'Clients').glob('*/audit.ndjson'))
        self.assertEqual(len(logs),2)
        names=set()
        for log in logs:
            rows=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertTrue(all('session' in r for r in rows))
            tool_results=[r for r in rows if r['event']=='tool-result']
            self.assertEqual(4,len(tool_results))
            self.assertTrue(all(r['session']==config.session for r in tool_results[:3]))
            # The answers no longer carry these numbers, the log still does.
            self.assertEqual(len({r['request_id'] for r in tool_results[:3] if r['request_id']}),3)
            names.update(r['data']['self_reported_client']['name'] for r in rows if r['event']=='client-observed')
            self.assertNotIn('a\\r\\nb',log.read_text())
        self.assertEqual(names,{'synthetic-code-host','synthetic-desktop-host'})
        self.assertEqual([c.get('operation') for c in self.fixture.requests],['status','list','get-field']*2)

    async def test_kit_moved_unicode_and_tamper_rejected(self):
        moved=self.base/'Kopie ä mit Leerzeichen'
        shutil.copytree(KIT,moved,ignore=shutil.ignore_patterns('__pycache__'))
        self.assertEqual(host.kit_identity(KIT),host.kit_identity(moved))
        source=moved/'host_adapter.py';source.write_bytes(source.read_bytes()+b'\n# changed\n')
        with self.assertRaises(BridgeError) as caught:host.kit_identity(moved)
        self.assertEqual(caught.exception.code,'kit-file-changed')

    async def test_generated_setup_and_powershell_parser_unicode_quotes(self):
        moved=self.base/'Kit O\u2018\u2019\u201a\u201bNeil'
        shutil.copytree(KIT,moved,ignore=shutil.ignore_patterns('__pycache__'))
        connection=self.base/'Privat ä'
        setup.initialize(connection,'h'+'2'*30,'Synthetic Cloud',Path(sys.executable),root=moved)
        self.assertFalse((connection/'activation.json').exists())
        ps=connection/'Start-Claude-Code.ps1'
        script="param($p);$t=$null;$e=$null;[void][Management.Automation.Language.Parser]::ParseFile($p,[ref]$t,[ref]$e);if($e.Count){$e|% Message;exit 1}"
        parser=self.base/'parse.ps1';parser.write_text(script,encoding='utf-8-sig')
        result=subprocess.run(['powershell.exe','-NoProfile','-File',str(parser),str(ps)],capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        macro_text=(connection/'Citavi-Verbinden.cs').read_text(encoding='utf-8')
        self.assertIsNone(__import__('re').search(r'\{\{[A-Z_]+\}\}',macro_text))
        self.assertIn('CloudWritesEnabled = false',macro_text)
        self.assertIn('CloudOriginalWritesEnabled = false',macro_text)
        first=json.loads((connection/'claude-code.mcp.json').read_bytes())
        second=json.loads((connection/'claude-desktop.fragment.json').read_bytes())
        self.assertEqual(first,second)
        # AP-19: start_code does NOT require an active session; with missing claude_executable it fails cleanly
        # before starting any process, and with a configured executable it logs under Logs/claude-start-*.json.
        m_cfg=json.loads((connection/'machine.json').read_bytes())
        m_cfg['claude_executable']=None
        (connection/'machine.json').write_text(json.dumps(m_cfg),encoding='utf-8')
        env={**os.environ,'PYTHONPATH':str(KIT/'src'),'PATH':'','USERPROFILE':str(self.base)}
        start=subprocess.run([sys.executable,'-B',str(connection/'Start-Claude-Code.py')],
                             capture_output=True,timeout=20,env=env)
        self.assertEqual(start.returncode,2)
        self.assertIn(b'Citavi setup stopped:',start.stderr)
        self.assertNotIn(b'ModuleNotFoundError',start.stderr)
        with self.assertRaises(ValueError):setup.initialize(connection,'h'+'3'*30,'Other',Path(sys.executable),root=moved)

    async def test_ap19_start_code_without_session_logs_under_logs_and_prefers_native_claude(self):
        conn = self.base / 'CodeStartConn'
        fake_home = self.base / 'FakeHome'
        native_bin = fake_home / '.local' / 'bin'
        native_bin.mkdir(parents=True)
        native_claude = native_bin / ('claude.exe' if os.name == 'nt' else 'claude')
        native_claude.write_bytes(b'placeholder')
        with unittest.mock.patch('pathlib.Path.home', return_value=fake_home):
            self.assertEqual(setup.default_claude_executable(), str(native_claude))
        setup.initialize(conn, 'h' + '2' * 30, 'Synthetic Cloud', Path(sys.executable), root=KIT, claude=native_claude)
        fake_child = unittest.mock.Mock(pid=42424)
        with unittest.mock.patch.object(setup.subprocess, 'Popen', return_value=fake_child) as popen:
            receipt = setup.start_code(conn, root=KIT)
        self.assertTrue(popen.called)
        self.assertEqual(receipt.parent, conn / 'Logs')
        data = json.loads(receipt.read_bytes())
        self.assertEqual(data['process_id'], 42424)
        self.assertFalse(data['session_preflight_required'])

    @unittest.skipUnless(os.environ.get('CITAVI_TEST_UV') and shutil.which('node'), 'Set CITAVI_TEST_UV and node for UV_OFFLINE unpacked extension smoke')
    async def test_ap19_unpacked_mcpb_first_start_succeeds_with_uv_offline(self):
        import zipfile
        uv_exe = Path(os.environ['CITAVI_TEST_UV'])
        spec_b = importlib.util.spec_from_file_location('ap19_build', KIT / 'tools/build.py')
        build_mod = importlib.util.module_from_spec(spec_b)
        spec_b.loader.exec_module(build_mod)
        mcpb_path = self.base / 'ext.mcpb'
        build_mod.build_kit(KIT, mcpb_path)
        unpacked = self.base / 'unpacked-ext'
        with zipfile.ZipFile(mcpb_path) as zf:
            zf.extractall(unpacked)
        conn = self.base / 'OfflineConn'
        setup.initialize(conn, 'h' + '2' * 30, 'Synthetic Offline', uv_exe, root=KIT)
        # Pre-populate connection/Cache/uv (from seeded project cache if provided for sandboxed offline runs,
        # otherwise via normal online sync_environments), then prove unpacked .mcpb starts with UV_OFFLINE=1:
        seed_cache = os.environ.get('CITAVI_TEST_UV_CACHE')
        if seed_cache and Path(seed_cache).is_dir():
            shutil.copytree(seed_cache, conn / 'Cache' / 'uv', dirs_exist_ok=True)
            setup.sync_environments(conn, KIT, uv_exe, offline=True)
        else:
            setup.sync_environments(conn, KIT, uv_exe, offline=False)
        # Launch freshly unpacked extension (different project path -> uv rebuilds package) with UV_OFFLINE=1 and uv via PATH:
        env = {k: v for k, v in os.environ.items() if k in ('TEMP', 'TMP', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA')}
        env['PATH'] = str(uv_exe.parent) + os.pathsep + os.environ.get('PATH', '')
        env['UV_OFFLINE'] = '1'
        params = StdioServerParameters(
            command=shutil.which('node'),
            args=[str(unpacked / 'desktop' / 'launch.cjs'), '--connection-dir', str(conn)],
            env=env,
        )
        async with asyncio.timeout(60):
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertEqual(len(tools.tools), 9)
                reply = await client.call_tool('bridge_status', {})
                self.assertTrue(reply.is_error)
                self.assertEqual(reply.structured_content['control']['code'], 'no-active-bridge-session')

    async def test_ap15_starts_without_session_and_with_closed_session_returns_hint(self):
        # Scenario A (no activation.json at all) AND closed activation both start cleanly,
        # list all 5 tools, return no-active-bridge-session + German control.hint, and touch 0 bridge files.
        self.prepare()
        (self.connection/'activation.json').unlink()
        params=StdioServerParameters(command=sys.executable,
             args=['-B',str(KIT/'host_adapter.py'),'--connection-dir',str(self.connection)],
             env={'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(KIT/'src')})
        async with asyncio.timeout(25):
            async with Client(params) as client:
                tools=await client.list_tools()
                self.assertEqual({t.name for t in tools.tools},{'bridge_status','list_references','get_field','export_snapshot','plan_word_chapters','setup_status','setup_initialize','setup_update','setup_rebind'})
                reply=await client.call_tool('bridge_status',{})
                self.assertTrue(reply.is_error)
                ctrl=reply.structured_content['control']
                self.assertEqual(ctrl['outcome'],'rejected-before-publication')
                self.assertEqual(ctrl['code'],'no-active-bridge-session')
                self.assertIn(self.fixture.config.project_name,ctrl['hint'])
                self.assertIn('Citavi-Verbinden.cs',ctrl['hint'])
        self.assertFalse(self.fixture.requests)
        self.assertFalse(list(self.fixture.session.glob('*.request.xml')))

        # Re-activate and then close manifest: server still starts and returns no-active-bridge-session
        c=self.fixture.config
        bootstrap.activate(self.connection,c.session,c.project_key,c.process_id,root=KIT)
        self.assertEqual([c.get('operation') for c in self.fixture.requests], ['status'])
        self.fixture.manifest.set('state','closed');self.fixture.write_manifest()
        async with asyncio.timeout(25):
            async with Client(params) as client:
                tools=await client.list_tools()
                self.assertEqual(len(tools.tools),9)
                reply=await client.call_tool('list_references',{'offset':0,'limit':5})
                self.assertTrue(reply.is_error)
                ctrl=reply.structured_content['control']
                self.assertEqual(ctrl['outcome'],'rejected-before-publication')
                self.assertEqual(ctrl['code'],'no-active-bridge-session')
                self.assertIn('Citavi-Verbinden.cs',ctrl['hint'])
        self.assertEqual([c.get('operation') for c in self.fixture.requests], ['status'])
        audit_logs=list((self.connection/'Logs'/'Clients').glob('*/audit.ndjson'))
        self.assertGreaterEqual(len(audit_logs),2)

    async def test_ap15_bad_machine_settings_still_hard_fails_at_startup(self):
        self.prepare()
        m=json.loads((self.connection/'machine.json').read_bytes())
        m['kit_id']='0'*64
        (self.connection/'machine.json').write_text(json.dumps(m),encoding='utf-8')
        env={**os.environ,'PYTHONPATH':str(KIT/'src'),'PYTHONDONTWRITEBYTECODE':'1'}
        result=await asyncio.to_thread(subprocess.run,[sys.executable,'-B',str(KIT/'host_adapter.py'),
            '--connection-dir',str(self.connection)],capture_output=True,env=env,timeout=20)
        self.assertEqual(result.returncode,2)
        self.assertIn(b'machine-settings-mismatch',result.stderr)
        self.assertFalse(self.fixture.requests)

    async def test_ap16_real_stdio_scenario_d_automatic_session_takeover(self):
        c1 = self.prepare()
        params = StdioServerParameters(
            command=sys.executable,
            args=['-B', str(KIT / 'host_adapter.py'), '--connection-dir', str(self.connection)],
            env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(KIT / 'src')},
        )
        async with asyncio.timeout(35):
            async with Client(params) as client:
                r1 = await client.call_tool('bridge_status', {'verbose': True})
                self.assertFalse(r1.is_error, r1)
                self.assertEqual(r1.structured_content['control']['session'], c1.session)
                self.assertNotIn('session_changed', r1.structured_content['control'])

                # Close S1 and start S2 (same project, live PID = os.getpid()), WITHOUT restarting MCP client:
                self.fixture.manifest.set('state', 'closed')
                self.fixture.write_manifest()
                self.fixture.close()

                s2_token = 'b' * 32
                s2_dir = self.fixture.bridge / s2_token
                s2_dir.mkdir()
                self.fixture.session = s2_dir
                self.fixture.config = replace(c1, session=s2_token)
                self.fixture.manifest.set('state', 'open')
                self.fixture.manifest.set('session', s2_token)
                self.fixture.manifest.set('directory', str(s2_dir))
                self.fixture.manifest.set('processId', str(os.getpid()))
                self.fixture.write_manifest()
                (self.connection / 'Launches' / (s2_token + '.xml')).write_bytes(
                    ET.tostring(ET.Element('launch', session=s2_token, project_key=c1.project_key,
                                           process_id=str(os.getpid())))
                )
                activate_fixture(bootstrap, self.connection, s2_token, c1.project_key, os.getpid(), root=KIT)
                self.fixture.stop.clear()
                self.fixture.start()

                r2 = await client.call_tool('bridge_status', {})
                self.assertFalse(r2.is_error, r2)
                ctrl2 = r2.structured_content['control']
                self.assertEqual(ctrl2['session'], s2_token)
                self.assertTrue(ctrl2['session_changed'])
                self.assertEqual(ctrl2['previous_session'], c1.session)

                # Subsequent call on S2 omits session_changed
                r3 = await client.call_tool('bridge_status', {'verbose': True})
                self.assertFalse(r3.is_error, r3)
                self.assertEqual(r3.structured_content['control']['session'], s2_token)
                self.assertNotIn('session_changed', r3.structured_content['control'])

    @unittest.skipUnless(os.environ.get('CITAVI_TEST_UV'),'Set CITAVI_TEST_UV for locked uv packaging smoke')
    async def test_locked_uv_real_stdio(self):
        self.prepare()
        env={k:v for k,v in os.environ.items() if k.startswith('UV_') or k in ('TEMP','TMP','SYSTEMROOT')}
        env.update(UV_PROJECT_ENVIRONMENT=str(self.base/'uv-python'),UV_PYTHON=sys.executable,
                   PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='')
        params=StdioServerParameters(command=os.environ['CITAVI_TEST_UV'],
            args=['run','--offline','--locked','--project',str(KIT),'python','-B',str(KIT/'host_adapter.py'),
                  '--connection-dir',str(self.connection)],env=env)
        async with asyncio.timeout(45):
            async with Client(params) as client:
                reply=await client.call_tool('bridge_status',{})
                self.assertFalse(reply.is_error,reply)
                self.assertTrue(reply.structured_content['control']['adapter_read_only'])
        self.assertEqual([c.get('operation') for c in self.fixture.requests],['status'])


if __name__=='__main__':unittest.main(verbosity=2)
