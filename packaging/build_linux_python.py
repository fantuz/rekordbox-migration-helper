"""Build shared CPython for PyInstaller; manylinux's wheel interpreter is static."""
import argparse
from hashlib import sha256
import json
import os
import platform
import posixpath
import shutil
from pathlib import Path
import subprocess
import tarfile
import urllib.request

from runtime_versions import pinned_python

# The version comes from python-runtimes.json (#216); add the official source checksum here when it changes.
SOURCE_SHA256S={'3.14.11':'700b6544c39dab58dcde2d9358e77a3408995aa1bf9fa6eb51105432fe4e6335'}
VERSION=pinned_python('linux-x86_64')
SOURCE_URL='https://www.python.org/ftp/python/'+VERSION+'/Python-'+VERSION+'.tar.xz'
if VERSION not in SOURCE_SHA256S:raise RuntimeError('No source checksum recorded for CPython '+VERSION)
SOURCE_SHA256=SOURCE_SHA256S[VERSION]
PREFIX=Path('/opt/workbench-python')
OPENSSL_VERSION='3.5.10'
OPENSSL_SHA256='809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03'
OPENSSL_URL=f'https://github.com/openssl/openssl/releases/download/openssl-{OPENSSL_VERSION}/openssl-{OPENSSL_VERSION}.tar.gz'


def runtime_context():
    packages=('bzip2-devel','libffi-devel','xz-devel','perl-core','sqlite-devel','zlib-devel')
    return {'source_sha256':SOURCE_SHA256,'openssl_sha256':OPENSSL_SHA256,
            'builder_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
            'version':VERSION,'architecture':platform.machine(),
            'image':os.environ.get('LIBRARY_WORKBENCH_BUILD_IMAGE'),
            'compiler':subprocess.check_output(['gcc','--version'],text=True).splitlines()[0],
            'development_packages':subprocess.check_output(
                ['rpm','-q','--qf','%{NAME}-%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\\n',*packages],
                text=True).splitlines()}


def cache_key(context):
    return sha256(json.dumps(context, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def validate_runtime():
    subprocess.run([str(PREFIX/'bin'/('python'+VERSION.rsplit('.',1)[0])),'-c',
                    'import bz2,ctypes,hashlib,lzma,sqlite3,ssl,sys,sysconfig; '
                    'assert sys.version.split()[0]=="'+VERSION+'"; '
                    'assert sysconfig.get_config_var("Py_ENABLE_SHARED"); '
                    'assert ssl.OPENSSL_VERSION.split()[:2]==["OpenSSL","'+OPENSSL_VERSION+'"]; '
                    'print(ssl.OPENSSL_VERSION)'],check=True)


def build_openssl(build,env):
    """Keep the glibc baseline and link CPython to a known LTS build, not the host's 1.1.1."""
    archive=build/f'openssl-{OPENSSL_VERSION}.tar.gz'
    with urllib.request.urlopen(OPENSSL_URL,timeout=120) as response,archive.open('wb') as output:
        while block:=response.read(2*1024**2):output.write(block)
    if sha256(archive.read_bytes()).hexdigest()!=OPENSSL_SHA256:
        raise RuntimeError('Official OpenSSL source checksum mismatch')
    with tarfile.open(archive) as package:package.extractall(build,filter='data')
    source=build/f'openssl-{OPENSSL_VERSION}'
    prefix=build/'openssl-runtime'
    # PIC archives are linked into the Python extensions. Do not replace system libraries.
    subprocess.run(['./Configure','linux-x86_64','no-shared','no-tests','-fPIC',
                    '--prefix='+str(prefix),'--libdir=lib','--openssldir=/etc/pki/tls'],
                   cwd=source,env=env,check=True)
    subprocess.run(['make','-j2','build_sw'],cwd=source,env=env,check=True)
    subprocess.run(['make','install_sw'],cwd=source,env=env,check=True)
    return prefix


def restore_runtime(cache,context):
    archive=cache/'python-runtime.tar.gz';manifest=cache/'runtime.json'
    if not archive.is_file() or not manifest.is_file():
        print('No complete shared CPython checkpoint available')
        return False
    extracting=False
    try:
        record=json.loads(manifest.read_text(encoding='utf-8'))
        if not isinstance(record,dict) or record.get('context')!=context:
            raise ValueError('runtime build context changed')
        if record.get('sha256')!=sha256(archive.read_bytes()).hexdigest():
            raise ValueError('archive checksum mismatch')
        with tarfile.open(archive) as package:
            members=package.getmembers()
            for member in members:
                name=member.name
                parts=name.split('/')
                if not name or name.startswith('/') or '\\' in name or '..' in parts or parts[0]!=PREFIX.name:
                    raise ValueError('archive member outside the runtime prefix')
                if member.issym() or member.islnk():
                    target=member.linkname
                    if not target or target.startswith('/') or '\\' in target:
                        raise ValueError('invalid archive link target')
                    resolved=posixpath.normpath(posixpath.join(posixpath.dirname(name),target) if member.issym() else target)
                    if resolved.split('/')[0]!=PREFIX.name:
                        raise ValueError('archive link outside the runtime prefix')
            if sum(m.size for m in members)>1024**3:
                raise ValueError('runtime archive exceeds the size limit')
            extracting=True
            package.extractall(PREFIX.parent,filter='data')
        validate_runtime()
        print('Restored and validated shared CPython runtime cache')
        return True
    except (OSError,ValueError,KeyError,tarfile.TarError,subprocess.CalledProcessError) as error:
        print(f'Compiling pinned CPython after checkpoint validation failed ({error})')
        if extracting and PREFIX.exists():shutil.rmtree(PREFIX)
        return False


def save_runtime(cache,context):
    cache.mkdir(parents=True,exist_ok=True);archive=cache/'python-runtime.tar.gz'
    with tarfile.open(archive,'w:gz',dereference=False) as package:package.add(PREFIX,arcname=PREFIX.name)
    (cache/'runtime.json').write_text(json.dumps({'context':context,'sha256':sha256(archive.read_bytes()).hexdigest()},indent=2),encoding='utf-8')


def main():
    root=Path(__file__).resolve().parents[1]
    build=root/'.build/linux-python';build.mkdir(parents=True,exist_ok=True)
    cache=root/'.build/runtime-cache';context=runtime_context()
    source_record={'version':VERSION,'url':SOURCE_URL,'sha256':SOURCE_SHA256,'shared_library':True,
                   'openssl':{'version':OPENSSL_VERSION,'url':OPENSSL_URL,'sha256':OPENSSL_SHA256}}
    source_manifest=root/'.build/linux-python-source.json'
    if restore_runtime(cache,context):
        source_manifest.write_text(json.dumps(source_record,indent=2),encoding='utf-8')
        return 'restored'
    archive=build/('Python-'+VERSION+'.tar.xz')
    with urllib.request.urlopen(SOURCE_URL,timeout=90) as response,archive.open('wb') as output:
        while block:=response.read(2*1024**2):output.write(block)
    if sha256(archive.read_bytes()).hexdigest()!=SOURCE_SHA256:
        raise RuntimeError('Official CPython source checksum mismatch')
    with tarfile.open(archive) as package:package.extractall(build,filter='data')
    source=build/('Python-'+VERSION)
    env={**os.environ,'CC':'gcc','CXX':'g++'}
    openssl=build_openssl(build,env)
    # No PGO/LTO cycle: this is a build tool/runtime, not a benchmark build.
    subprocess.run(['./configure','--prefix='+str(PREFIX),'--enable-shared','--without-static-libpython',
                    '--with-openssl='+str(openssl),'--with-ensurepip=install',
                    'LDFLAGS=-Wl,-rpath,'+str(PREFIX/'lib')],cwd=source,env=env,check=True)
    subprocess.run(['make','-j2'],cwd=source,env=env,check=True)
    subprocess.run(['make','install'],cwd=source,env=env,check=True)
    validate_runtime()
    save_runtime(cache,context)
    source_manifest.write_text(json.dumps(source_record,indent=2),encoding='utf-8')
    return 'built'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    options=parser.add_mutually_exclusive_group()
    options.add_argument('--cache-key',action='store_true',help='print a key for the installed build environment')
    options.add_argument('--status-file',type=Path,help='write restored or built on success')
    args=parser.parse_args()
    if args.cache_key:
        print(cache_key(runtime_context()))
    else:
        status=main()
        if args.status_file:args.status_file.write_text(status+'\n',encoding='utf-8')
