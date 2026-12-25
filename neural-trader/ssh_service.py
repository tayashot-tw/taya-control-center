"""User-started hourly BE92U log capture. Credentials arrive only on stdin."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import socket
import sys
import time
import uuid

import paramiko
from app_paths import ROOT
from safe_storage import atomic_json

STATUS = ROOT/'runs/ssh-status.json'
LOGS = ROOT/'runs/service-logs/router'
KNOWN = Path.home()/'.ssh/known_hosts'
# Fixed commands only; user-entered strings never become shell commands.
COMMANDS = {'clock':'date -u; uptime', 'kernel':'dmesg | tail -n 2000',
            'syslog':'tail -n 4000 /tmp/syslog.log', 'previous':'tail -n 2000 /tmp/syslog.log-1',
            'jffs':'tail -n 2000 /jffs/syslog.log'}


def fingerprint(key):
    return 'SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')


class TrustPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, approved=None):
        self.approved = approved

    def missing_host_key(self, client, hostname, key):
        actual = fingerprint(key)
        if actual != self.approved:
            raise UnknownHost(actual)
        client.get_host_keys().add(hostname, key.get_name(), key)
        KNOWN.parent.mkdir(parents=True,exist_ok=True)
        client.save_host_keys(str(KNOWN))


class UnknownHost(Exception):
    pass


def connect(config):
    host = config.get('host','192.0.2.1')
    if not isinstance(host,str) or len(host)>253 or not re.fullmatch(r'[A-Za-z0-9.:-]+',host):
        raise ValueError('Invalid SSH host')
    port=int(config.get('port',22))
    if not 1<=port<=65535:
        raise ValueError('Invalid SSH port')
    client=paramiko.SSHClient()
    if KNOWN.exists():
        client.load_host_keys(str(KNOWN))
    client.set_missing_host_key_policy(TrustPolicy(config.get('approved_fingerprint')))
    try:
        client.connect(host,port=port,username=config.get('username','routeradmin'),password=config.get('password'),
                       look_for_keys=False,allow_agent=False,timeout=10,auth_timeout=15,banner_timeout=15)
        return client
    except Exception:
        client.close()
        raise


def redact(text):
    return re.sub(r'(?i)((?:password|passwd|secret|authorization|api[_ -]?key|access[_ -]?token)\s*[:=]\s*)[^\s,;]+',r'\1[REDACTED]',text)


def capture(config):
    with connect(config) as client:
        results={}
        for name,command in COMMANDS.items():
            stdin,stdout,stderr=client.exec_command(command,timeout=20)
            stdin.close()
            # Bound captures; never read configurations, credentials or private keys.
            value=stdout.read(180000).decode('utf-8',errors='replace')
            error=stderr.read(2048).decode('utf-8',errors='replace')
            results[name]={'text':redact(value),'error':redact(error)}
        key=client.get_transport().get_remote_server_key()
    LOGS.mkdir(parents=True,exist_ok=True)
    stamp=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())
    name=f'be92u-{stamp}-{uuid.uuid4().hex[:12]}.json.gz'
    record={'schema':'router-log-v1','at':time.time(),'device':'BE92U',
            'host_fingerprint':fingerprint(key),'logs':results}
    compressed=gzip.compress(json.dumps(record,ensure_ascii=False).encode(),mtime=0)
    if len(compressed)>1024*1024:
        raise ValueError('Router snapshot too large')
    target=LOGS/name
    temp=target.with_suffix('.partial')
    temp.write_bytes(compressed)
    temp.replace(target)
    return name


def status(phase, **extra):
    atomic_json(STATUS,{'phase':phase,'at':time.time(),**extra})


def run(check=False):
    config=json.loads(sys.stdin.readline(16385))
    if not isinstance(config,dict):
        raise ValueError('Invalid SSH request')
    if check:
        try:
            with connect(config) as client:
                value={'ok':True,'fingerprint':fingerprint(client.get_transport().get_remote_server_key())}
        except UnknownHost as exc:
            value={'ok':False,'needs_trust':True,'fingerprint':str(exc)}
        except paramiko.BadHostKeyException:
            value={'ok':False,'error':'HOST_KEY_CHANGED'}
        except paramiko.AuthenticationException:
            value={'ok':False,'error':'AUTHENTICATION_FAILED'}
        except (OSError,paramiko.SSHException):
            value={'ok':False,'error':'NETWORK_UNAVAILABLE'}
        print(json.dumps(value),flush=True)
        return
    stop=ROOT/'runs/SSH_STOP'
    # User Start removes this flag; a worker must never clear an existing Stop itself.
    interval=3600
    due=0
    last_file=None
    failures=0
    while not stop.exists():
        if time.time()>=due:
            try:
                last_file=capture(config)
                failures=0
                due=time.time()+interval
                status('waiting',last_file=last_file,next_capture=due,interval_seconds=interval)
            except (paramiko.AuthenticationException,paramiko.BadHostKeyException,UnknownHost):
                status('verification_required',reason='SSH_CREDENTIAL_OR_HOST_KEY',last_file=last_file)
                return
            except (OSError,paramiko.SSHException,EOFError):
                failures+=1
                status('network_wait',reason='SSH_NETWORK',attempt=failures,last_file=last_file)
                # Keep overdue capture pending; once network returns take one fresh snapshot.
                for _ in range(min(60,2**min(failures,6))):
                    if stop.exists():
                        break
                    time.sleep(1)
                continue
        time.sleep(1)
    status('stopped',reason='USER_STOP',last_file=last_file)


if __name__=='__main__':
    run('--check' in sys.argv)
