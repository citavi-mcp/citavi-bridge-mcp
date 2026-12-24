"""Explicit macro activation. Never discovers a latest session or opens a project."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import uuid

from citavi_bridge_mcp.client import FileClient
from citavi_bridge_mcp.config import BRIDGE_IMPLEMENTATION_VERSION, Config, TOKEN
from citavi_bridge_mcp.hints import activation_report
from citavi_bridge_mcp.safety import BridgeError,ClientLock,absolute,exact_canonical_child,publish_new,read_bytes,strict_json,xml
from host_adapter import ROOT,digest,kit_identity,machine_settings


def replace_activation(path,data):
    """Atomic replacement; owned temps only. Does not change existing running servers."""
    temp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    owned=False
    try:
        with temp.open("xb") as stream:
            owned=True;stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if owned:temp.unlink(missing_ok=True)


PROBE_TIMEOUT_SECONDS = 10


def _probe_status(config):
    # A manifest only proves the form was created. Require a fresh, read-only
    # round trip before publishing any binding or READY marker. Do not wait for
    # client.lock under activation.lock (normal clients take them in reverse order).
    client = FileClient(replace(config, timeout_seconds=PROBE_TIMEOUT_SECONDS), lock_wait_seconds=0)
    response, context = client.status()
    claimed = exact_canonical_child(config.bridge_root, config.session,
                                    context["request_id"] + ".claimed.xml", must_exist=True)
    command = xml(read_bytes(claimed, 64 * 1024))
    if (command.tag != "command" or command.get("operation") != "status"
            or command.get("requestId") != context["request_id"]
            or command.get("attemptId") != context["attempt_id"]
            or command.get("session") != config.session
            or response.get("name") != config.project_name
            or response.get("type") != config.project_type):
        raise BridgeError("activation-probe-mismatch")
    client.check_manifest()


def activate(connection,token,key,pid,root=ROOT):
    connection=absolute(str(connection))
    if not isinstance(token,str) or not TOKEN.fullmatch(token):raise BridgeError("invalid-session")
    kit_id=kit_identity(root)
    machine=machine_settings(connection,kit_id)
    launch=xml(read_bytes(exact_canonical_child(connection,"Launches",token+".xml",must_exist=True),64*1024))
    if (launch.tag!="launch" or launch.get("session")!=token or launch.get("project_key")!=key
            or launch.get("process_id")!=str(pid)):
        raise BridgeError("launch-receipt-mismatch")
    bridge=exact_canonical_child(connection,"bridge-data",must_exist=True)
    if absolute(machine["bridge_root"])!=bridge:raise BridgeError("foreign-bridge-root")
    manifest=xml(read_bytes(exact_canonical_child(connection,"bridge-data",token,"manifest.xml",must_exist=True),64*1024))
    sessions_root=exact_canonical_child(connection,"Sessions")
    sessions_root.mkdir(exist_ok=True)
    exact_canonical_child(connection,"Sessions",must_exist=True)
    session=exact_canonical_child(connection,"Sessions",token)
    if session!=connection/"Sessions"/token:raise BridgeError("session-path-redirected")
    with ClientLock(exact_canonical_child(connection,"activation.lock")):
        # Serialize the full publication. An explicit retry may reuse only byte-identical
        # immutable metadata; never overwrite an old binding or follow a latest pointer.
        session.mkdir(exist_ok=True)
        session=exact_canonical_child(connection,"Sessions",token,must_exist=True)
        output=exact_canonical_child(connection,"Sessions",token,"Outputs")
        if output!=session/"Outputs":raise BridgeError("output-path-redirected")
        output.mkdir(exist_ok=True)
        output=exact_canonical_child(connection,"Sessions",token,"Outputs",must_exist=True)
        project_type=machine["project_type"]
        local = project_type == "DesktopSQLite"
        project_path=machine["project_path"] if local else "cloud:"+machine["cloud_id"]
        write_mode=machine.get("write_mode","readonly")
        is_read_only=write_mode in ("readonly", "LocalReadOnly")
        manifest_cloud_mode=manifest.get("cloudMode","")
        if local:
            if manifest_cloud_mode != write_mode or manifest.get("planProtocol") != "1":
                raise BridgeError("write-mode-manifest-mismatch")
        elif is_read_only:
            if manifest_cloud_mode and manifest_cloud_mode!="CloudReadOnly":
                raise BridgeError("write-mode-manifest-mismatch")
        else:
            if manifest_cloud_mode!=write_mode or manifest.get("planProtocol")!="1":
                raise BridgeError("write-mode-manifest-mismatch")
        config=Config(bridge,token,key,machine["project_name"],project_type,project_path,pid,
                      manifest.get("startedUtc",""),output,tuple(absolute(p) for p in machine["input_roots"]),30,BRIDGE_IMPLEMENTATION_VERSION)
        FileClient(config).check_manifest()
        _probe_status(config)
        payload=json.dumps({"schema":1,**asdict(config)},default=str,ensure_ascii=True,indent=2).encode()
        def immutable(filename,data):
            path=exact_canonical_child(connection,"Sessions",token,filename)
            if path.exists():
                path=exact_canonical_child(connection,"Sessions",token,filename,must_exist=True)
                if read_bytes(path,64*1024)!=data:raise BridgeError("existing-session-metadata-mismatch")
            else:publish_new(path,data)
        immutable("binding.json",payload)
        receipt={"schema":1,"kit_id":kit_id,"binding_path":"Sessions/"+token+"/binding.json","binding_sha256":digest(payload),
                 "session":token,"project_key":key,"process_id":pid,"started_utc":config.started_utc,
                 "project_name":config.project_name,"project_path":config.project_path,"implementation_version":BRIDGE_IMPLEMENTATION_VERSION}
        ready_doc={"state":"READY","session":token,"read_only":is_read_only,
                   "binding_sha256":digest(payload),"reconnect_required":False,"remoteVerified":False}
        if not is_read_only:
            ready_doc["write_mode"]=write_mode
        immutable("READY.json",json.dumps(ready_doc,indent=2).encode())
        # A delayed bootstrap for a now-closed session cannot overwrite a newer activation.
        FileClient(config).check_manifest()
        replace_activation(exact_canonical_child(connection,"activation.json"),json.dumps(receipt,ensure_ascii=True,indent=2).encode())
    prune_old_sessions(connection, current_token=token, project_key=key, project_path=project_path)
    return config


_SNAPSHOT_ROOT = re.compile(rb"\A(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*\?>\s*)?<CitaviExchangeData[\s/>]")


def _is_snapshot_export(path: Path) -> bool:
    """Recognize regenerable snapshots by their root element. Plans, user exports and attachments never match."""
    if path.suffix.lower() != ".xml":
        return False
    with path.open("rb") as stream:
        return _SNAPSHOT_ROOT.match(stream.read(4096)) is not None


def prune_old_sessions(
    connection: Path,
    *,
    current_token: str,
    project_key: str,
    project_path: str,
    max_age_hours: float = 48.0,
    now_utc: datetime | None = None,
) -> int:
    """Nonfatally prune recognized snapshots of closed, retirable sessions older than max_age_hours.

    Write plans, RIS exports, attachments and unknown files stay, together with the session metadata they belong to.
    A missing manifest or exportsRetirable other than "true" blocks pruning, as in the bridge itself.
    """
    removed = 0
    try:
        now = now_utc if now_utc is not None else datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=max_age_hours)
        cutoff_ts = cutoff.timestamp()
        sessions_root = exact_canonical_child(connection, "Sessions", must_exist=True)
        launches_root = exact_canonical_child(connection, "Launches")
        for entry in list(sessions_root.iterdir()):
            try:
                old_token = entry.name
                if old_token == current_token or not TOKEN.fullmatch(old_token):
                    continue
                session_dir = exact_canonical_child(connection, "Sessions", old_token, must_exist=True)
                if not session_dir.is_dir():
                    continue
                # A missing or unreadable manifest raises here and keeps the session.
                verified_manifest = exact_canonical_child(connection, "bridge-data", old_token, "manifest.xml", must_exist=True)
                m = xml(read_bytes(verified_manifest, 64 * 1024))
                if (
                    m.tag != "bridge"
                    or m.get("state") != "closed"
                    or m.get("session") != old_token
                    or m.get("projectKey") != project_key
                    or os.path.normcase(m.get("projectPath", "")) != os.path.normcase(project_path)
                    or m.get("exportsRetirable") != "true"
                ):
                    continue
                closed_raw = (m.get("closedUtc") or "").strip()
                if not closed_raw:
                    continue
                try:
                    closed_dt = datetime.fromisoformat(closed_raw.replace("Z", "+00:00"))
                except ValueError:
                    continue
                if closed_dt.tzinfo is None or closed_dt > cutoff:
                    continue
                # Verify every file inside Sessions/<old_token> (including Outputs/) is regular and older than cutoff.
                snapshots: list[Path] = []
                metadata: list[Path] = []
                keep_session = False
                outputs_dir: Path | None = None
                has_recent_or_unsafe = False
                for child in session_dir.iterdir():
                    st = child.lstat()
                    if stat.S_ISLNK(st.st_mode):
                        has_recent_or_unsafe = True
                        break
                    if child.name == "Outputs" and stat.S_ISDIR(st.st_mode):
                        outputs_dir = exact_canonical_child(connection, "Sessions", old_token, "Outputs", must_exist=True)
                        for out_item in outputs_dir.iterdir():
                            ost = out_item.lstat()
                            if not stat.S_ISREG(ost.st_mode) or ost.st_mtime > cutoff_ts:
                                has_recent_or_unsafe = True
                                break
                            verified = exact_canonical_child(connection, "Sessions", old_token, "Outputs", out_item.name, must_exist=True)
                            if _is_snapshot_export(verified):
                                snapshots.append(verified)
                            else:
                                keep_session = True
                        if has_recent_or_unsafe:
                            break
                    elif stat.S_ISREG(st.st_mode):
                        if st.st_mtime > cutoff_ts:
                            has_recent_or_unsafe = True
                            break
                        if child.name in ("binding.json", "READY.json"):
                            metadata.append(exact_canonical_child(connection, "Sessions", old_token, child.name, must_exist=True))
                        else:
                            keep_session = True
                    else:
                        has_recent_or_unsafe = True
                        break
                if has_recent_or_unsafe:
                    continue
                for fpath in snapshots if keep_session else snapshots + metadata:
                    fpath.unlink()
                    removed += 1
                if keep_session:
                    continue
                if outputs_dir is not None and outputs_dir.exists() and not any(outputs_dir.iterdir()):
                    outputs_dir.rmdir()
                    removed += 1
                if session_dir.exists() and not any(session_dir.iterdir()):
                    session_dir.rmdir()
                    removed += 1
                # Also prune matching old Launches/<old_token>.xml receipt if older than cutoff.
                launch_file = launches_root / f"{old_token}.xml"
                if launch_file.exists():
                    try:
                        vl = exact_canonical_child(connection, "Launches", f"{old_token}.xml", must_exist=True)
                        lst = vl.lstat()
                        if stat.S_ISREG(lst.st_mode) and lst.st_mtime <= cutoff_ts:
                            vl.unlink()
                            removed += 1
                    except (BridgeError, OSError):
                        pass
            except (BridgeError, OSError):
                continue
    except Exception:
        return removed
    return removed


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection-dir",required=True,type=Path)
    parser.add_argument("--session",required=True)
    parser.add_argument("--project-key",required=True)
    parser.add_argument("--process-id",required=True,type=int)
    args=parser.parse_args()
    try:
        activate(args.connection_dir,args.session,args.project_key,args.process_id)
        print("READY: session explicitly activated; reconnect Claude Code/Desktop to this session.")
        return 0
    except (BridgeError,OSError,ValueError,KeyError,TypeError) as exc:
        code=exc.code if isinstance(exc,BridgeError) else "activation-failed"
        print(activation_report(code),file=__import__("sys").stderr)
        return 2


if __name__=="__main__":raise SystemExit(main())
