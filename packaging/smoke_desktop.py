"""Exercise source startup or the actual Windows, macOS or Linux package."""
import argparse
from io import BytesIO
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile


FIXTURE='''
import sys
from pathlib import Path
from native_export import mutable_copy
path=Path(sys.argv[1])
db=mutable_copy(path)
db.executescript("""
CREATE TABLE djmdContent(ID TEXT,Title TEXT,FolderPath TEXT,Rating INTEGER,DJPlayCount INTEGER,Analysed INTEGER,rb_local_deleted INTEGER);
CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,Comment TEXT,rb_local_deleted INTEGER);
INSERT INTO djmdContent VALUES ('synthetic-1','Synthetic CI track','C:/Smoke/track.mp3',3,0,1,0);
INSERT INTO djmdCue VALUES ('synthetic-cue','synthetic-1','CUE(Auto)',0);
""")
db.commit()
db.close()
'''


def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--application",type=Path,help="Extracted Windows portable application folder")
    group.add_argument("--macos-app",type=Path,help="Self-contained macOS .app bundle")
    group.add_argument("--linux-application",type=Path,help="Self-contained Linux application folder")
    group.add_argument("--source",type=Path,help="Application source folder")
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    root=(args.application or args.macos_app or args.linux_application or args.source).resolve()
    runtime=root/"runtime/python.exe" if args.application else Path(sys.executable)
    app_dir=root/"app" if args.application else Path(__file__).resolve().parents[1] if args.macos_app or args.linux_application else root
    mac_binary=root/"Contents/MacOS/Library Workbench"
    linux_binary=root/'Library Workbench'
    launcher=([str(root/"Library Workbench.exe")] if args.application else [str(mac_binary if args.macos_app else linux_binary),"--no-browser","--port","0"] if args.macos_app or args.linux_application else [str(runtime),str(app_dir/"desktop_launcher.py"),"--no-browser","--port","0"])
    with tempfile.TemporaryDirectory(prefix="Workbench smoke 日本 é ") as temporary:
        work=Path(temporary)
        data=work/"workspace"
        source=work/"source library"
        source.mkdir()
        subprocess.run([str(runtime),"-c",FIXTURE,str(source/"master.db")],cwd=app_dir,check=True)
        original=sha256((source/"master.db").read_bytes()).hexdigest()
        env={**os.environ,"LIBRARY_WORKBENCH_DATA_DIR":str(data),"LIBRARY_WORKBENCH_NO_BROWSER":"1"}
        if args.application or args.macos_app or args.linux_application:
            for name in ("PYTHONPATH","PYTHONHOME","DYLD_LIBRARY_PATH","LD_LIBRARY_PATH"):env.pop(name,None)
            env["PATH"]=os.pathsep.join([str(Path(os.environ.get("SystemRoot","C:/Windows"))/"System32"),os.environ.get("SystemRoot","C:/Windows")]) if args.application else str(work/'no-external-programs') if args.linux_application else "/usr/bin:/bin:/usr/sbin:/sbin"
        smoke=[str(mac_binary if args.macos_app else linux_binary),"--smoke-test"] if args.macos_app or args.linux_application else [str(runtime),str(app_dir/"desktop_launcher.py"),"--smoke-test"]
        macos_runtime=None
        # Every package reports the CPython, OpenSSL, SQLite and SQLCipher it loaded; the manifest keeps them (#217).
        measured=subprocess.run(smoke,cwd=app_dir,env=env,capture_output=True,text=True,encoding='utf-8',timeout=300)
        print(measured.stdout,end='',flush=True)
        if measured.returncode:
            raise RuntimeError(f"Packaged smoke test failed ({measured.returncode}): {measured.stderr}")
        evidence=json.loads(measured.stdout)
        if evidence.get('status')!='passed' or not isinstance(evidence.get('runtime_versions'),dict):
            raise RuntimeError('Packaged smoke test did not report the runtime versions it loaded')
        runtime_versions=evidence['runtime_versions']
        if args.macos_app:
            if not isinstance(evidence.get('macos_frozen_runtime'),dict):
                raise RuntimeError('Frozen macOS smoke test did not report its actual Python and OpenSSL runtime')
            macos_runtime=evidence['macos_frozen_runtime']
        # The Windows GUI shortcut intentionally does not forward arguments or
        # wait for its child. The portable console command uses bundled python.exe.
        headless = smoke[:-1] + ["health-check"]
        health_report = work / "health report.json"
        health_data = work / "headless workspace"
        health = subprocess.run(
            [*headless, str(source), "--report", str(health_report), "--data-dir", str(health_data)],
            cwd=work, env=env, timeout=60, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if health.returncode not in (0, 1) or not health_report.is_file():
            raise RuntimeError(f"Headless health check failed ({health.returncode}): {health.stderr}")
        health_json = json.loads(health_report.read_text(encoding="utf-8"))
        version_file = root / "VERSION"
        if args.macos_app:
            version_file = root / "Contents/Resources/VERSION"
        elif args.linux_application:
            version_file = root / "_internal/VERSION"
        assert health_json["tool_version"] == version_file.read_text(encoding="utf-8").strip()
        assert health_json["exit_status"] == health.returncode
        assert health_json["source"] == {"kind": "library folder", "tracks": 1}
        assert "findings" not in health_json
        assert not data.exists(), "Desktop workspace was created by the headless command"
        assert not (health_data / "instance.json").exists() and not (health_data / "desktop.lock").exists()
        assert not list((health_data / ".temporary").iterdir())
        assert sha256((source / "master.db").read_bytes()).hexdigest() == original
        failed_report = work / "failed report.json"
        failed = subprocess.run(
            [*headless, str(work / "missing library"), "--report", str(failed_report)],
            cwd=work, env=env, timeout=60, capture_output=True,
        )
        assert failed.returncode == 2 and not failed_report.exists()
        token=base=None
        process=None
        def request(path,body=None):
            headers={"Content-Type":"application/json"}
            if token:headers["X-Workbench-Token"]=token
            payload=json.dumps(body).encode() if body is not None else None
            req=urllib.request.Request(base+path,data=payload,headers=headers)
            with urllib.request.urlopen(req,timeout=10) as response:return json.load(response)
        with (work/"process.log").open("w",encoding="utf-8") as log:
            process=subprocess.Popen(launcher,cwd=root,env=env,stdout=log,stderr=log)
            try:
                deadline=time.monotonic()+60
                while time.monotonic()<deadline:
                    try:
                        info=json.loads((data/"instance.json").read_text())
                        base=info["url"]
                        status=request("/api/status")
                        if status["app_id"]=="library-workbench":break
                    except (OSError,ValueError,KeyError):pass
                    time.sleep(.2)
                else:raise RuntimeError("Desktop startup timed out: "+(work/"process.log").read_text())
                token=status["token"]
                workspace=request("/api/workspace")
                assert Path(workspace["root"])==data.resolve()
                # Exercise optional keyring discovery in the actual native
                # bundle without a Dropbox account, token or network request.
                dropbox=request('/api/dropbox/status')
                assert dropbox['configured'] is False and dropbox['connected'] is False
                assert isinstance(dropbox['credential_storage']['available'],bool)
                assert dropbox['redirect_uri']==base+'/api/dropbox/callback'
                with urllib.request.urlopen(base+'/static/dropbox.js',timeout=10) as response:
                    assert b'DropboxConnector' in response.read()
                google=request('/api/google-drive/status')
                assert google['configured'] is False and google['connected'] is False
                assert isinstance(google['credential_storage']['available'],bool)
                assert google['redirect_uri']==base+'/api/google-drive/callback'
                cloud=request('/api/cloud-setup/status')
                assert set(cloud['providers'])=={'dropbox','google_drive'}
                assert not any(state['connected'] for state in cloud['providers'].values())
                with urllib.request.urlopen(base+'/static/cloud-setup.js',timeout=10) as response:
                    assert b'CloudConnections' in response.read()
                with urllib.request.urlopen(base,timeout=10) as response:
                    assert b"Source analyzer" in response.read()
                if args.application or args.macos_app or args.linux_application:
                    subprocess.run(launcher,cwd=root,env=env,check=True,timeout=20)
                    assert json.loads((data/"instance.json").read_text())["pid"]==info["pid"]
                started=request("/api/analyzer",{"path":str(source),"version":"7.0.0"})
                deadline=time.monotonic()+60
                while time.monotonic()<deadline:
                    job=request("/api/tasks/"+started["job"])
                    if job["status"]=="error":raise RuntimeError(job["message"])
                    if job["status"]=="complete":break
                    time.sleep(.2)
                else:raise RuntimeError("Source analyzer timed out")
                result=job["result"]
                assert result["read_status"]=="checked",result["messages"]
                assert result["database"]["counters"]["tracks"]==1
                assert result["database"]["integrity_ok"]
                assert result["source_writes"] is False
                assert sha256((source/"master.db").read_bytes()).hexdigest()==original
                saved=request("/api/analyzer/"+result["id"]+"/report")
                assert saved["database"]["counters"]["tracks"]==1
                lab=request('/api/lab')
                assert request('/api/docs')['chapters']
                assert 'html' in request('/api/docs/interface')
                with urllib.request.urlopen(base+'/api/i18n.js',timeout=10) as response:
                    translations=response.read().decode('utf-8')
                assert 'WORKBENCH_LOCALES' in translations and 'Ελληνικά' in translations and 'Русский' in translations
                assert lab['musicbrainz_enabled'] is False
                started=request('/api/lab/snapshots',{'source':result['id'],'label':'Synthetic CI lab'})
                deadline=time.monotonic()+30
                while time.monotonic()<deadline:
                    captured=request('/api/tasks/'+started['job'])
                    if captured['status']=='error':raise RuntimeError(captured['message'])
                    if captured['status']=='complete':break
                    time.sleep(.2)
                else:raise RuntimeError('Library lab capture timed out')
                sid=captured['result']['id']
                insight=request('/api/insights/options?snapshot='+sid)
                assert insight['entries']==1
                assert request('/api/insights/tonality?snapshot='+sid)['summary']['entries']==1
                bubble=request('/api/insights/bubbles?snapshot='+sid)
                assert bubble['summary']['entries']==1 and sum(g['entries'] for g in bubble['groups'])==1
                ranked=request('/api/insights/tracks?snapshot='+sid+'&perspective=all')
                assert ranked['rows'][0]['id']=='synthetic-1'
                with urllib.request.urlopen(base+'/static/d3-hierarchy-3.1.2.min.js',timeout=10) as response:
                    assert b'pack' in response.read()
                reviewed=request('/api/lab/tracks?snapshot='+sid)
                assert reviewed['unlocked'] is False
                request('/api/lab/unlock',{'snapshot':sid,'unlocked':True})
                saved=request('/api/lab/overrides',{'snapshot':sid,'track_id':'synthetic-1','field':'genre','value':'Synthetic House','edit_revision':reviewed['edit_revision']})
                assert request('/api/lab/tracks?snapshot='+sid)['override_fields']==1
                request('/api/lab/unlock',{'snapshot':sid,'unlocked':False})
                request('/api/lab/overrides',{'snapshot':sid,'track_id':'synthetic-1','field':'comment','value':'Synthetic private working comment','edit_revision':saved['edit_revision']})
                detail=request('/api/lab/track?snapshot='+sid+'&track_id=synthetic-1')
                assert detail['unlocked'] is False and detail['overrides']['comment']['value']=='Synthetic private working comment'
                # This fixture deliberately references absent audio. Exercise the
                # explicit opt-in and wait for the local availability/preview job.
                started=request('/api/lab/musicbrainz/preview',{'snapshot':sid,'speed':'gentle','include_unavailable':True})
                deadline=time.monotonic()+30
                while time.monotonic()<deadline:
                    preview_job=request('/api/tasks/'+started['job'])
                    if preview_job['status']=='error':raise RuntimeError(preview_job['message'])
                    if preview_job['status']=='complete':break
                    time.sleep(.2)
                else:raise RuntimeError('Local enrichment preview timed out')
                preview=preview_job['result']
                assert preview['summary']['seconds_per_request']==3 and preview['summary']['requests']==0
                assert preview['summary']['playable_only'] is False
                started=request("/api/quick-export",{"source":result["id"],"title":"Synthetic offline CI explorer"})
                deadline=time.monotonic()+30
                while time.monotonic()<deadline:
                    quick=request("/api/tasks/"+started["job"])
                    if quick["status"]=="error":raise RuntimeError(quick["message"])
                    if quick["status"]=="complete":break
                    time.sleep(.2)
                else:raise RuntimeError("Offline explorer export timed out")
                assert quick["result"]["tracks"]==1
                for file in quick["result"]["files"]:
                    with urllib.request.urlopen(base+file["download"],timeout=10) as response:content=response.read()
                    if file["kind"]=="html":
                        assert b"Synthetic CI track" in content and b"C:/Smoke/track.mp3" not in content
                    else:
                        with zipfile.ZipFile(BytesIO(content)) as archive:
                            assert archive.testzip() is None and "index.html" in archive.namelist()
                assert sha256((source/"master.db").read_bytes()).hexdigest()==original
                disposable=request('/api/import',{'zip':'synthetic.zip','xml':'synthetic.xml'})
                req=urllib.request.Request(base+'/api/upload/'+disposable['session']+'/zip',data=b'synthetic disposable copy',method='PUT',headers={'X-Workbench-Token':token})
                with urllib.request.urlopen(req,timeout=10) as response:assert json.load(response)['bytes']>0
                temporary_info=request('/api/cleanup')
                assert temporary_info['bytes']>0
                checks={"status":"passed","platform":platform.platform(),"launcher":"portable executable" if args.application else "macOS app bundle" if args.macos_app else "Linux portable ELF" if args.linux_application else "Python source",
                        "external_python_unavailable":bool(args.linux_application),
                        "host_tls_roots_without_network":"passed" if args.linux_application else "not exercised",
                        "encrypted_sqlcipher_read_write":"passed","http_startup":"passed","unicode_workspace_path":"passed",
                        "headless_health_check":"passed",
                        "read_only_analyzer":"passed","source_sha256_unchanged":True,"json_report_download":"passed",
                        "offline_html_and_minisite_export":"passed","library_lab_capture_and_staged_edit":"passed","musicbrainz_local_preview_no_network":"passed",
                        "dj_insights_and_bubble_aggregation":"passed","dropbox_setup_and_os_credential_backend":"passed",
                        "google_drive_and_cloud_setup_without_authorization":"passed",
                        "free_comment_staging_with_other_fields_locked":"passed",
                        "repeat_launch":"passed" if args.application or args.macos_app or args.linux_application else "not exercised","rekordbox_restore":"not exercised"}
            finally:
                if base and token:
                    try:request("/api/desktop/stop",{'acknowledged':True})
                    except OSError:pass
                if process:
                    try:process.wait(timeout=15)
                    except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
                deadline=time.monotonic()+15
                while (data/"instance.json").exists() and time.monotonic()<deadline:time.sleep(.2)
                if (data/"instance.json").exists():raise RuntimeError("Desktop did not stop cleanly")
        assert not Path(temporary_info['directory']).exists(),'Temporary analysis copies survived acknowledged shutdown'
        assert (data/'analyzers'/result['id']/'report.json').is_file()
        assert (data/'analyzers'/result['id']/'comparison.json').is_file()
        assert (data/'workbench-sidecar.sqlite3').is_file()
        assert list((data/'quick-exports').glob('*/library.html'))
        assert json.loads((data/'cleanup-last.json').read_text())['phase']=='complete'
        checks.update(temporary_file_cleanup='passed',reports_decisions_and_exports_preserved='passed')
        if macos_runtime is not None:checks['macos_frozen_runtime']=macos_runtime
        checks['runtime_versions']=runtime_versions
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(checks,indent=2),encoding="utf-8")
        print(json.dumps(checks,indent=2))


if __name__=="__main__":main()
