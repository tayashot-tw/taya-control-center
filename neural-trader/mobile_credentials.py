"""Phone-to-Windows encrypted, expiring credential handoff; no plaintext relay."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time
import uuid

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from app_paths import ROOT
from safe_storage import atomic_json

RUNS=ROOT/'runs'
KINDS={'bigone','router_ssh','nas_ssh','hostkey','stop_policy'}


class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]


def protect(raw, decrypt=False):
    if os.name!='nt':
        raise RuntimeError('Windows DPAPI required')
    buffer=ctypes.create_string_buffer(raw)
    source=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)))
    result=Blob()
    api=ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not api(ctypes.byref(source),None,None,None,None,1,ctypes.byref(result)):
        raise OSError('Windows credential protection failed')
    try:
        return ctypes.string_at(result.data,result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)


def private_key():
    folder=Path(os.environ['LOCALAPPDATA'])/'TAYA/ControlCenter'
    path=folder/'mobile-key.bin'
    if not path.exists():
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        raw=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
        folder.mkdir(parents=True,exist_ok=True)
        # Exclusive creation prevents accidentally rotating a concurrent request's key.
        try:
            with path.open('xb') as output:
                output.write(protect(raw))
        except FileExistsError:
            pass
    return serialization.load_pem_private_key(protect(path.read_bytes(),True),password=None)


def load_requests():
    try:
        return json.loads((RUNS/'mobile-requests.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return []


def request(kind,target=None):
    if kind not in KINDS:
        raise ValueError('Unsupported verification kind')
    public=private_key().public_key().public_numbers()
    encode=lambda n:base64.urlsafe_b64encode(n.to_bytes((n.bit_length()+7)//8,'big')).decode().rstrip('=')
    row={'id':uuid.uuid4().hex,'kind':kind,'expires':int(time.time()*1000)+600000,
         'public_key':{'kty':'RSA','n':encode(public.n),'e':encode(public.e)},'target':target or {}}
    existing=[r for r in load_requests() if r['expires']>time.time()*1000 and not r.get('consumed') and r['kind']!=kind]
    atomic_json(RUNS/'mobile-requests.json',existing+[row])
    gateway=os.environ.get('TAYA_GATEWAY_URL','https://monitor.example.com').rstrip('/')
    return {'id':row['id'],'url':f'{gateway}/_taya/control','kind':kind}


def validate_values(kind,values):
    if not isinstance(values,dict):
        raise ValueError('Invalid credential payload')
    if kind=='bigone':
        from dashboard import credentials
        key,secret=credentials(values)
        return {'key':key,'secret':secret}
    if kind in ('router_ssh','nas_ssh'):
        password=values.get('password')
        if not isinstance(password,str) or not 1<=len(password)<=4096 or '\0' in password:
            raise ValueError('Invalid SSH credential')
        return {'password':password}
    if kind=='hostkey':
        fp=values.get('approved_fingerprint','')
        if not isinstance(fp,str) or not fp.startswith('SHA256:') or len(fp)>100:
            raise ValueError('Invalid host key approval')
        return {'approved_fingerprint':fp}
    from stop_policy import validate
    return validate(values)


def decrypt_submission(key,item,expected):
    if item['id']!=expected['id'] or item['kind']!=expected['kind'] or item['expires']!=expected['expires'] or item['expires']<time.time()*1000:
        raise ValueError('Expired or mismatched verification')
    cipher=item['cipher']
    unwrap=key.decrypt(base64.b64decode(cipher['wrapped_key'],validate=True),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    raw=AESGCM(unwrap).decrypt(base64.b64decode(cipher['iv'],validate=True),base64.b64decode(cipher['ciphertext'],validate=True),expected['id'].encode())
    data=json.loads(raw)
    if any(data[k]!=expected[k] for k in ('id','kind','expires')):
        raise ValueError('Credential context mismatch')
    values=validate_values(expected['kind'],data['values'])
    if expected['kind']=='hostkey' and values['approved_fingerprint']!=expected['target'].get('fingerprint'):
        raise ValueError('Host key approval mismatch')
    return values


def process_inbox():
    requests=load_requests()
    ready=[]
    key=None
    folder=RUNS/'mobile-secrets'
    folder.mkdir(parents=True,exist_ok=True)
    for row in requests:
        path=RUNS/'mobile-inbox'/(row['id']+'.json')
        secret=folder/(row['id']+'.bin')
        if row.get('consumed'):
            if secret.exists():
                ready.append({'id':row['id'],'kind':row['kind']})
            path.unlink(missing_ok=True)
            continue
        if not path.exists() or row['expires']<time.time()*1000:
            continue
        try:
            key=key or private_key()
            values=decrypt_submission(key,json.loads(path.read_text()),row)
            payload={'id':row['id'],'kind':row['kind'],'expires':int(time.time()*1000)+120000,'values':values,'target':row.get('target',{})}
            secret.write_bytes(protect(json.dumps(payload).encode()))
            row['consumed']=True
            path.unlink()
            ready.append({'id':row['id'],'kind':row['kind']})
        except (OSError,ValueError,KeyError,TypeError,InvalidTag):
            row['error']='INVALID_OR_EXPIRED_SUBMISSION'
    atomic_json(RUNS/'mobile-requests.json',requests)
    return {'ready':ready}


def read_once(identifier):
    if len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):
        raise ValueError('Invalid credential id')
    path=RUNS/'mobile-secrets'/(identifier+'.bin')
    payload=json.loads(protect(path.read_bytes(),True))
    path.unlink()
    if payload['expires']<time.time()*1000:
        raise ValueError('Credential handoff expired')
    return payload


def run(mode):
    data=json.loads(sys.stdin.readline(16385))
    if mode=='mobile-request':
        result=request(data['kind'],data.get('target'))
    elif mode=='mobile-process':
        result=process_inbox()
    elif mode=='mobile-read':
        result=read_once(data['id'])
    else:
        raise ValueError('Invalid mobile worker mode')
    # Only the native GUI receives mobile-read output over its anonymous pipe.
    print(json.dumps(result,ensure_ascii=False),flush=True)
