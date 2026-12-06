"""Desktop entry point shared by Linux and the portable Windows application."""
import argparse
from contextlib import contextmanager
import errno
import html
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
import signal
from platform_paths import default_data_directory,configure_packaged_certificates,frozen_macos_bundle,keep_private


def open_browser(url):
    if not (getattr(sys,'frozen',False) and sys.platform=='linux'):
        return webbrowser.open(url)
    # xdg-open/the system browser must use host libraries, not bundled Python's.
    present='LD_LIBRARY_PATH' in os.environ;bundled=os.environ.get('LD_LIBRARY_PATH')
    original=os.environ.get('LD_LIBRARY_PATH_ORIG')
    if original:os.environ['LD_LIBRARY_PATH']=original
    else:os.environ.pop('LD_LIBRARY_PATH',None)
    try:return webbrowser.open(url)
    finally:
        if present:os.environ['LD_LIBRARY_PATH']=bundled
        else:os.environ.pop('LD_LIBRARY_PATH',None)


def acquire_lock(path):
    stream=path.open("a+b")
    if stream.seek(0,2)==0:
        stream.write(b"0")
        stream.flush()
    stream.seek(0)
    try:
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        stream.close()
        return None
    return stream


def existing_instance(path):
    try:
        info=json.loads(path.read_text(encoding="utf-8"))
        with urllib.request.urlopen(info["url"]+"/api/status",timeout=2) as response:
            if json.load(response).get("app_id")=="library-workbench":
                return info["url"]
    except (OSError,ValueError,KeyError):
        pass
    return None


# Start-up stops below this much free space in the data folder: the app could not save its work.
MINIMUM_FREE_BYTES=32*1024**2


def host_environment():
    """The environment for a desktop helper: a frozen Linux build passes the host libraries, not its own."""
    env=os.environ.copy()
    if getattr(sys,'frozen',False) and sys.platform=='linux':
        original=env.get('LD_LIBRARY_PATH_ORIG')
        if original:env['LD_LIBRARY_PATH']=original
        else:env.pop('LD_LIBRARY_PATH',None)
    return env


ALERT_SECONDS=300  # An unattended launch (no one to close the dialog) still ends.


def alert(text,echo=True):
    """Show ``text`` where a desktop launch can see it; a double-clicked app has no terminal.

    ``echo`` also prints it on standard error, for a launch from a terminal. On macOS and with zenity the
    dialog closes by itself after ``ALERT_SECONDS``; the Windows message box waits to be closed.
    """
    if echo:print(text,file=sys.stderr,flush=True)
    if os.name=="nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,text,"Library Workbench",0x10)
        return
    if sys.platform=="darwin":
        # The text travels as an argument, never inside the script, so no quoting can break out of it.
        command=["osascript","-e","on run argv","-e",
                 'display alert "Library Workbench" message (item 1 of argv) as critical giving up after '+str(ALERT_SECONDS),
                 "-e","end run",text]
    elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return
    elif shutil.which("zenity"):
        # zenity and notification servers read Pango markup; escape it so the text shows as written.
        command=["zenity","--error","--title=Library Workbench","--timeout="+str(ALERT_SECONDS),"--text="+html.escape(text,quote=False)]
    elif shutil.which("notify-send"):
        command=["notify-send","--urgency=critical","--app-name=Library Workbench","--","Library Workbench",html.escape(text,quote=False)]
    else:
        return
    try:
        subprocess.run(command,env=host_environment(),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       check=False,timeout=ALERT_SECONDS+10)
    except (OSError,subprocess.SubprocessError):pass  # The text is already on standard error; TimeoutExpired is a SubprocessError.


def size_text(value):
    for unit in ("bytes","KB","MB","GB"):
        if value<1024 or unit=="GB":return (f"{value:,} {unit}" if unit=="bytes" else f"{value:,.1f} {unit}")
        value/=1024


def data_folder():
    """The data folder a launch uses, or None when even its name cannot be worked out."""
    try:return Path(os.environ.get("LIBRARY_WORKBENCH_DATA_DIR") or default_data_directory(Path(__file__).parent)).expanduser()
    except (OSError,RuntimeError,ValueError):return None


def free_space(folder):
    """Free bytes on the disk that holds ``folder`` (or its nearest existing parent), or None."""
    if folder is None:return None
    for candidate in (folder,*folder.parents):
        try:
            if candidate.exists():return shutil.disk_usage(candidate).free
        except OSError:return None
    return None


def check_free_space(data):
    free=free_space(data)
    if free is not None and free<MINIMUM_FREE_BYTES:
        raise OSError(errno.ENOSPC,"Not enough free space for the data folder (at least "+size_text(MINIMUM_FREE_BYTES)+" is needed)")


def startup_failure_message(error,data):
    """Say why start-up failed, where the data folder is, and how much space is free when space is the cause."""
    reason=str(error) or type(error).__name__
    if isinstance(error,OSError) and error.strerror:reason=error.strerror+(": "+str(error.filename) if error.filename else "")
    parts=["Library Workbench could not start: "+reason.rstrip(".")+"."]
    if data is not None:parts.append("Data folder: "+str(data)+".")
    if isinstance(error,OSError) and error.errno in (errno.ENOSPC,errno.EROFS):
        free=free_space(data)
        if error.errno==errno.EROFS:parts.append("The disk that holds the data folder is read-only.")
        if free is not None:parts.append("Free space there: "+size_text(free)+".")
        parts.append("Free some space or choose another data folder with LIBRARY_WORKBENCH_DATA_DIR, then start again.")
    else:
        parts.append("See application.log in the data folder for details.")
    return " ".join(parts)


def smoke_test():
    import tempfile
    import lxml.etree
    from tinytag import TinyTag
    import wave
    from engine import open_master
    from native_export import mutable_copy
    tls_roots='not exercised'
    if getattr(sys,'frozen',False) and sys.platform=='linux':
        import ssl
        assert ssl.create_default_context().cert_store_stats()['x509_ca']>0,'No trusted OS certificates available'
        tls_roots='loaded from host CA store; no network request'
    with tempfile.TemporaryDirectory() as tmp:
        audio=Path(tmp)/'synthetic.wav'
        with wave.open(str(audio),'wb') as out:out.setparams((1,2,8000,0,'NONE','not compressed'));out.writeframes(b'\0\0'*80)
        assert TinyTag.get(str(audio),image=False).duration>0
        path=Path(tmp)/"smoke.db"
        db=mutable_copy(path)
        db.execute("CREATE TABLE smoke(value TEXT)")
        db.execute("INSERT INTO smoke VALUES ('ready')")
        db.commit()
        db.close()
        check=open_master(path.resolve())
        assert check.execute("SELECT value FROM smoke").fetchone()==("ready",)
        check.close()
    print(json.dumps({"status":"passed","python":sys.version.split()[0],"sqlcipher":"encrypted read/write passed","lxml":lxml.etree.LXML_VERSION,'tls_roots':tls_roots}))


def workspace_directory(value):
    directory = Path(value).expanduser().resolve()
    bundle = frozen_macos_bundle()
    if bundle is None:
        return directory
    if len(directory.parts) < len(bundle.parts):
        return directory
    ancestor = Path(*directory.parts[:len(bundle.parts)])
    inside = ancestor == bundle
    if not inside:
        try:
            # resolve() can retain a case alias on case-insensitive APFS.
            inside = ancestor.samefile(bundle)
        except OSError:
            pass
    if inside:
        raise SystemExit("Choose a Library Workbench workspace outside the signed macOS application bundle.")
    return directory


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "health-check":
        # Enter before creating the desktop workspace, taking its lock, or importing the web app.
        from health_check import main as health_main
        raise SystemExit(health_main(sys.argv[2:], standalone=True, prog="Library Workbench health-check"))
    configure_packaged_certificates()
    parser=argparse.ArgumentParser(
        description="Library Workbench desktop application",
        epilog="Use health-check --help for the headless library checker.",
    )
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--no-browser",action="store_true",default=os.environ.get("LIBRARY_WORKBENCH_NO_BROWSER")=="1")
    parser.add_argument("--smoke-test",action="store_true")
    args=parser.parse_args()
    if args.smoke_test:
        smoke_test()
        return
    default=default_data_directory(Path(__file__).parent)
    data=workspace_directory(os.environ.get("LIBRARY_WORKBENCH_DATA_DIR",default))
    os.environ["LIBRARY_WORKBENCH_DATA_DIR"]=str(data)
    data.mkdir(mode=0o700,parents=True,exist_ok=True)
    keep_private(data)
    file_lock=acquire_lock(data/"desktop.lock")
    instance=data/"instance.json"
    if file_lock is None:
        for _ in range(30):
            url=existing_instance(instance)
            if url:
                if not args.no_browser:open_browser(url)
                print("Library Workbench is already running at "+url)
                return
            time.sleep(.1)
        alert("Another Library Workbench instance is starting. Try again shortly.")
        return
    check_free_space(data)
    handler=RotatingFileHandler(data/"application.log",maxBytes=2*1024**2,backupCount=2,encoding="utf-8")
    logging.basicConfig(level=logging.INFO,handlers=[handler])
    from data_folder import NewerDataFolder
    try:
        from app import app
    except NewerDataFolder as error:
        logging.error("%s",error)
        file_lock.close()
        raise  # run() shows the message in a dialog, and the launch ends with a failure status.
    serve_application(app,args.port,args.no_browser,instance)
    file_lock.close()


def serve_application(app,port,no_browser=True,instance=None):
    from werkzeug.serving import make_server
    try:
        server=make_server("127.0.0.1",port,app,threaded=True)
    except SystemExit:
        server=make_server("127.0.0.1",0,app,threaded=True)
    url="http://127.0.0.1:"+str(server.server_port)
    if instance:instance.write_text(json.dumps({"url":url,"pid":os.getpid()}),encoding="utf-8")
    app.config["SHUTDOWN_CALLBACK"]=server.shutdown
    interrupted=False
    def on_interrupt(signum,frame):
        nonlocal interrupted
        if not interrupted:
            interrupted=True
            print('\nStop requested. Temporary XML/ZIP uploads, extracted databases and unfinished exports will be deleted. Originals, reports, decisions and completed exports are kept. Press Ctrl+C again to confirm, or use Stop and clean up in the browser.',flush=True)
            return
        app.config['REQUEST_SHUTDOWN'](True,'confirmed Ctrl+C')
    def on_terminate(signum,frame):app.config['REQUEST_SHUTDOWN'](True,'operating system termination',force=True)
    previous={}
    for sig,handler in ((signal.SIGINT,on_interrupt),(signal.SIGTERM,on_terminate)):
        previous[sig]=signal.signal(sig,handler)
    print("Library Workbench is running at "+url,flush=True)
    if not no_browser:open_browser(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if instance:instance.unlink(missing_ok=True)
        for sig,handler in previous.items():signal.signal(sig,handler)


@contextmanager
def windows_setup_guard():
    """Tell Windows Setup that it must wait for Workbench to stop."""
    if os.name != "nt":
        yield
        return

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = create(None, False, r"Local\LibraryWorkbenchInstaller")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        close(handle)


def run():
    try:
        with windows_setup_guard():
            main()
    except SystemExit as error:
        # A message (not a status number) ends a launch that cannot go on, such as a workspace inside the app bundle.
        if isinstance(error.code,str):alert("Library Workbench could not start: "+error.code,echo=False)  # Python prints the message itself.
        raise
    except Exception as error:
        logging.exception("Application startup failed")
        alert(startup_failure_message(error,data_folder()))
        raise


if __name__=="__main__":
    run()
