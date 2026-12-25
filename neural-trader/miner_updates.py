"""Official WildRig NG updates, staged validation and reversible activation."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
import zipfile

from app_paths import ROOT
from safe_storage import atomic_json

REPO='andru-kun/wildrig-ng'
API='https://api.github.com/repos/'+REPO+'/releases/latest'
MINER_HOME=Path(os.environ.get('LOCALAPPDATA',ROOT))/'TAYA/ControlCenter/miners'
CURRENT='1.0.11'


def version(value):
    match=re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)',str(value))
    if not match:
        raise ValueError('Unsupported official version tag')
    return tuple(map(int,match.groups()))


class OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        url=urlsplit(newurl)
        if url.scheme!='https' or url.hostname not in ('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'):
            raise ValueError('Untrusted download redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url,limit):
    request=Request(url,headers={'User-Agent':'TAYA-Control-Center/2.0','Accept':'application/vnd.github+json'})
    with build_opener(OfficialRedirect()).open(request,timeout=25) as response:
        raw=response.read(limit+1)
    if len(raw)>limit:
        raise ValueError('Official update response too large')
    return raw


def select_release(release,current=CURRENT):
    tag=release['tag_name']
    latest=version(tag)
    if release.get('draft') or release.get('prerelease'):
        return {'phase':'skipped_prerelease','current':current,'latest':tag}
    if latest<=version(current):
        return {'phase':'up_to_date','current':current,'latest':tag}
    if re.search(r'do not use|withdrawn|known.{0,30}(?:crash|reject)',release.get('body',''),re.I):
        return {'phase':'release_warning','current':current,'latest':tag}
    assets=[a for a in release.get('assets',[]) if a['name']==f'wildrig-ng-windows-{tag.lstrip("v")}.zip']
    if len(assets)!=1:
        raise ValueError('Official Windows package not uniquely identified')
    asset=assets[0]
    expected='https://github.com/'+REPO+'/releases/download/'+tag+'/'
    if asset['browser_download_url'] != expected + asset['name'] or not re.fullmatch(r'sha256:[a-f0-9]{64}',asset.get('digest','')):
        raise ValueError('Official URL or published SHA256 unavailable; automatic update withheld')
    if not 0<asset['size']<=120000000:
        raise ValueError('Official package size out of range')
    return {'phase':'available','current':current,'latest':tag,'asset':asset,
            'source':'https://github.com/'+REPO+'/releases/tag/'+tag}


def check():
    try:
        active=json.loads((MINER_HOME/'active-miner.json').read_text())
        current=active['version']
    except (OSError,ValueError,KeyError):
        current=CURRENT
    result=select_release(json.loads(fetch(API,1000000)),current)
    try:
        quarantined=json.loads((MINER_HOME/'quarantined-versions.json').read_text())
    except (OSError,ValueError):
        quarantined=[]
    if result['phase']=='available' and result['latest'] in quarantined:
        result={'phase':'quarantined','current':current,'latest':result['latest']}
    atomic_json(ROOT/'runs/miner-update-status.json',result)
    return result


def unpack(archive,directory):
    directory=Path(directory).resolve()
    with zipfile.ZipFile(archive) as package:
        entries=package.infolist()
        if len(entries)>2000 or sum(x.file_size for x in entries)>600000000:
            raise ValueError('Expanded package too large')
        for item in entries:
            target=(directory/item.filename).resolve()
            if not target.is_relative_to(directory) or re.match(r'^[A-Za-z]:',item.filename) or (item.external_attr>>16)&0o170000==0o120000:
                raise ValueError('Unsafe archive entry')
            if item.is_dir():
                continue
            # Never install or execute bundled scripts, pool configs or auto-start files.
            if target.suffix.lower() not in ('.exe','.dll','.bin','.cl','.txt','.md','.dat'):
                continue
            target.parent.mkdir(parents=True,exist_ok=True)
            with package.open(item) as source,target.open('wb') as output:
                output.write(source.read())
    # Identify the archive's entry, not leftovers from an earlier staging attempt.
    executables=[(directory/x.filename).resolve() for x in entries if not x.is_dir()
                 and Path(x.filename).name.lower() in ('wildrig.exe','wildrig-ng.exe')]
    if len(executables)!=1:
        raise ValueError('Candidate wildrig.exe not uniquely identified')
    exe=executables[0]
    if exe.name.lower()=='wildrig-ng.exe':
        normalized=exe.with_name('wildrig.exe')
        normalized.write_bytes(exe.read_bytes())
        exe=normalized
    return exe


def inspect_candidate(exe,tag):
    raw=exe.read_bytes()
    if raw[:2]!=b'MZ' or len(raw)<256:
        raise ValueError('Candidate is not a Windows executable')
    offset=int.from_bytes(raw[0x3c:0x40],'little')
    if raw[offset:offset+4]!=b'PE\0\0' or raw[offset+4:offset+6]!=b'\x64\x86':
        raise ValueError('Candidate is not Windows x64')
    def probe(args):
        result=subprocess.run([str(exe),*args],cwd=exe.parent,stdin=subprocess.DEVNULL,
            capture_output=True,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        text=(result.stdout+result.stderr).decode('utf-8',errors='replace')[:100000]
        if result.returncode!=0:raise ValueError('Candidate did not pass offline device/argument checks')
        return text
    version_text,help_text=probe(['--version']),probe(['--help'])
    if tag.lstrip('v') not in version_text or any(option not in help_text for option in ('--algo','--url','--user','--pass','--watchdog','--log-file')) or 'pearlhash' not in help_text:
        raise ValueError('Candidate CLI incompatible with current controller')
    if '--print-devices' in help_text:
        device_text=probe(['--algo','pearlhash','--print-devices'])
    elif all(option in help_text for option in ('--benchmark','--benchmark-timeout')):
        device_text=probe(['--algo','pearlhash','--benchmark','--benchmark-timeout','3'])
        if 'no pool connection' not in device_text.lower():raise ValueError('Offline benchmark not confirmed')
    else:raise ValueError('No supported offline GPU probe')
    if not ('nvidia' in device_text.lower() or re.search(r'GPU #\d+:.+\[arch: sm\d+\]',device_text)):
        raise ValueError('NVIDIA GPU not detected by candidate')
    return {'sha256':hashlib.sha256(raw).hexdigest(),'checks':['windows_x64','version','required_arguments','pearlhash','nvidia_device']}


def stage():
    result=check()
    if result['phase']!='available':
        return result
    tag=result['latest'];destination=MINER_HOME/tag.lstrip('v')
    destination.mkdir(parents=True,exist_ok=True)
    asset=result['asset']
    raw=fetch(asset['browser_download_url'],asset['size'])
    if len(raw)!=asset['size'] or hashlib.sha256(raw).hexdigest()!=asset['digest'].split(':')[1]:
        raise ValueError('Official download checksum mismatch')
    archive=destination/'official.zip'
    archive.write_bytes(raw)
    exe=unpack(archive,destination/'files')
    verified=inspect_candidate(exe,tag)
    manifest={'version':tag,'exe':str(exe),'sha256':verified['sha256'],
              'package_sha256':asset['digest'].split(':')[1],'checks':verified['checks']}
    atomic_json(MINER_HOME/'staged-miner.json',manifest)
    result={'phase':'staged','version':tag,'checks':verified['checks'],'activation':'waiting_until_miner_idle'}
    atomic_json(ROOT/'runs/miner-update-status.json',result)
    return result


def activate():
    manifest=json.loads((MINER_HOME/'staged-miner.json').read_text())
    exe=Path(manifest['exe']).resolve()
    if not exe.is_relative_to(MINER_HOME.resolve()) or exe.name.lower()!='wildrig.exe' or hashlib.sha256(exe.read_bytes()).hexdigest()!=manifest['sha256']:
        raise ValueError('Staged candidate changed; refused activation')
    path=MINER_HOME/'active-miner.json'
    try:
        previous=json.loads(path.read_text())
    except (OSError,ValueError):
        previous={'version':CURRENT,'bundled':True}
    atomic_json(path,{**manifest,'previous':previous})
    (MINER_HOME/'staged-miner.json').replace(MINER_HOME/'last-applied-miner.json')
    result={'phase':'activated','version':manifest['version'],'rollback_available':True}
    atomic_json(ROOT/'runs/miner-update-status.json',result)
    return result


def run(mode):
    # Parameters are fixed; no caller-supplied download URLs or executable commands.
    result={'miner-check':check,'miner-stage':stage,'miner-activate':activate}[mode]()
    print(json.dumps(result,ensure_ascii=False),flush=True)
