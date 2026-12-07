"""Exercise the production container using synthetic Home Assistant ingress traffic."""

import argparse
import subprocess
import uuid


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


def cleanup(*args):
    subprocess.run(["docker", *args], check=False, capture_output=True)


TRUSTED = """
import json
import sys
from pathlib import Path
import time
import urllib.error
import urllib.request
base = 'http://172.30.32.3:8099'
headers = {'X-Ingress-Path': '/api/hassio_ingress/synthetic-session', 'X-Remote-User-Id': 'synthetic-human'}
def request(method,path,value=None,extra=None):
    req=urllib.request.Request(base+path,data=json.dumps(value).encode() if value is not None else None,
        headers={**headers,**(extra or {})},method=method)
    for attempt in range(10):
        try:
            with urllib.request.urlopen(req,timeout=10) as response:
                data=response.read()
                return response.status,data,response.headers
        except urllib.error.HTTPError as error:
            rejected=json.loads(error.read())
            if error.code!=409 or rejected.get('error',{}).get('code')!='busy' or attempt==9:
                raise
            # Busy rejects admission before work; replay the exact same bytes.
            time.sleep(.1)
for attempt in range(30):
    try:
        status,data,response_headers=request('GET','/api/setup/status')
        break
    except urllib.error.URLError:
        if attempt==29: raise
        time.sleep(1)
setup=json.loads(data)
assert setup['stage'] in ('fresh','ready'),setup
cookie=response_headers['Set-Cookie'].split(';',1)[0]
headers.update({'Cookie':cookie,'Origin':base,'X-CSRF-Token':setup['csrf'],'Content-Type':'application/json'})
if sys.argv[1]=='create':
    assert setup['stage']=='fresh'
    assert json.loads(request('POST','/api/setup/fresh',{'timezone':'UTC'})[1])['stage']=='ready'
    envelope={'api_version':1,'request_id':'container-human-feedback','expected_revisions':{'report:human-report':0},
        'payload':{'kind':'report','id':'human-report','data':{'date':'2026-12-05','comment':'Synthetic explicit native smoke feedback'}}}
    assert json.loads(request('POST','/api/feedback',envelope)[1])['ok']
    status,data,_=request('POST','/api/host/render',{'request_id':'container-render'})
    assert status==202 and b'host-effect-' in data
    status,replayed,_=request('POST','/api/host/render',{'request_id':'container-render'})
    assert status==202 and json.loads(data)==json.loads(replayed)
    enabled=json.loads(request('POST','/api/native/bridge/enable',{'allowed_origins':['http://172.30.32.3:8100'],'peer_networks':['172.30.32.4/32']})[1])
    assert enabled['enabled'] and len(enabled['token'])>=32
    Path('/smoke-data/smoke-client-token').write_text(enabled['token'])
    assert 'token' not in json.loads(request('GET','/api/native/bridge/status')[1])
elif sys.argv[1]=='verify':
    assert setup['stage']=='ready'
    reports=json.loads(request('GET','/api/reports')[1])['value']['items']
    assert {row['id'] for row in reports}=={'human-report','mcp-report'}
    rotated=json.loads(request('POST','/api/native/bridge/rotate',{})[1])
    Path('/smoke-data/smoke-old-token').write_text(Path('/smoke-data/smoke-client-token').read_text())
    Path('/smoke-data/smoke-client-token').write_text(rotated['token'])
else:
    revoked=json.loads(request('POST','/api/native/bridge/revoke',{})[1])
    assert not revoked['enabled'] and 'token' not in revoked
assert b'<html' in request('GET','/')[1].lower()
assert request('GET',headers['X-Ingress-Path']+'/app.js')[1]
assert json.loads(request('GET','/api/dashboard')[1])['ok']
"""


BRIDGE = """
import json
import sys
import time
from pathlib import Path
import urllib.error
import urllib.request
base='http://172.30.32.3:8100'
headers={'Content-Type':'application/json','Authorization':'Bearer '+Path('/smoke-data/smoke-client-token').read_text()}
def call(operation,data,kind='query',extra=None,target='/coach-chat/v2'):
    req=urllib.request.Request(base+target,data=json.dumps({'kind':kind,'operation':operation,'data':data}).encode(),headers={**headers,**(extra or {})})
    for attempt in range(10):
        try:
            with urllib.request.urlopen(req,timeout=10) as response:return json.load(response)
        except urllib.error.HTTPError as error:
            rejected=json.loads(error.read())
            if error.code!=409 or rejected.get('error',{}).get('code')!='busy' or attempt==9:
                raise
            time.sleep(.1)
if len(sys.argv)>1 and sys.argv[1] in ('rotated','revoked'):
    extra={'Authorization':'Bearer '+Path('/smoke-data/smoke-old-token').read_text()} if sys.argv[1]=='rotated' else None
    try: call('negotiate',{'version':2},'protocol',extra=extra)
    except urllib.error.HTTPError as error: assert error.code==401
    else: raise AssertionError('Old or revoked connector credential was accepted')
    if sys.argv[1]=='revoked': raise SystemExit(0)
for attempt in range(30):
    try:
        assert call('negotiate',{'version':2},'protocol')['protocol_version']==2
        break
    except urllib.error.URLError:
        if attempt==29: raise
        time.sleep(1)
assert call('context',{})['ok']
envelope={'api_version':1,'request_id':'container-mcp-feedback','expected_revisions':{'report:mcp-report':0},
    'payload':{'kind':'report','id':'mcp-report','data':{'date':'2026-12-05','comment':'Synthetic explicit LAN connector feedback'}}}
assert call('upsert',envelope,'command')['ok']
for operation in ('apply_proposal','import_course','request_review','request_elevation'):
    try: result=call(operation,{},'command')
    except urllib.error.HTTPError as error: assert error.code==403
    else: assert not result['ok']
for extra,target in (({'Authorization':'Bearer incorrect'},'/coach-chat/v2'),({'Cookie':'forged'},'/coach-chat/v2'),({},'/api/session')):
    try: call('context',{},extra=extra,target=target)
    except urllib.error.HTTPError as error: assert error.code in (401,403,404)
    else: raise AssertionError('Dedicated bridge admitted forbidden authentication/route')
"""

RESTORE = """
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,'/opt/ai-running-coach/core')
from multisport_coach.production_migration import create_preservation,restore_preservation
from multisport_coach.host_runtime import HostRuntime
from multisport_coach.storage import Database
source=Path('/data/app/canonical/database.sqlite')
bundle=Path('/data/app/smoke-preservation')
# Container writer is stopped before this separate helper starts.
create_preservation(source,bundle,source_quiesced=True)
target=Path('/data/app/smoke-restore')
restore_preservation(bundle,target)
assert (target/'.offline').is_file()
with HostRuntime(Database(target/'database.sqlite',installation_id='ha-local')) as runtime:
    assert runtime._offline()
print('Cold preservation and offline restore passed in native image')
"""


UPGRADE = """
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch
from app.canonical_host import NativeHost
root=Path('/data/app/smoke-upgrade')
workspace=root/'workspace'
workspace.mkdir(parents=True)
with sqlite3.connect(workspace/'ai_coach_master.sqlite') as connection:
    connection.execute('CREATE TABLE activities(id INTEGER,type TEXT,source TEXT,distance_m REAL)')
    connection.execute("INSERT INTO activities VALUES(1,'running','garmin_personal',0)")
    connection.execute('CREATE TABLE unknown_history(value BLOB)')
    connection.execute('INSERT INTO unknown_history VALUES(?)',(b'unknown-synthetic-bytes',))
(workspace/'athlete.md').write_text(chr(10).join(['# Synthetic athlete','**Training Mode:** running','**Timezone:** UTC','**Heart Rate Zones:** Unknown','']))
(workspace/'training_plan.json').write_text(json.dumps({'sessions':[]}))
(workspace/'.env').write_text('COACH_PLANNING_MODE=economical'+chr(10))
originals={path.name:path.read_bytes() for path in workspace.iterdir()}
headers={'Host':'synthetic-ha','X-Remote-User-Id':'synthetic-human','X-Ingress-Path':'/api/hassio_ingress/synthetic'}
with patch('requests.Session',side_effect=AssertionError('No external clients during native migration')):
    host=NativeHost(root,start_workers=False)
    try:
        def call(method,path,payload=None):
            response=host.handle(method,path,headers,json.dumps(payload).encode() if payload is not None else b'',peer='172.30.32.2')
            value=json.loads(response.body)
            assert response.status in (200,202),(path,response.status,value)
            return value,response
        status,response=call('GET','/api/setup/status')
        assert status['stage']=='legacy'
        headers.update({'Cookie':response.headers['Set-Cookie'].split(';',1)[0],'Origin':'http://synthetic-ha','X-CSRF-Token':status['csrf'],'Content-Type':'application/json'})
        review,_=call('POST','/api/setup/prepare',{'source_stopped':True})
        import time
        for attempt in range(100):
            if review['stage']!='preparing': break
            time.sleep(.1)
            review,_=call('GET','/api/setup/status')
        assert review['stage']=='review' and host.runtime._offline(),review
        checkpoint=review['review']
        decisions={row['id']:row['payload']['allowed_dispositions'][0] for row in checkpoint['blockers']}
        active,_=call('POST','/api/setup/activate',{'checkpoint':checkpoint['checkpoint'],'decisions':decisions,'old_scheduler_disabled':True,'mode':'low_token'})
        assert active['stage']=='ready'
        assert {path.name:path.read_bytes() for path in workspace.iterdir()}==originals
    finally:
        host.close()
print('Native offline legacy preservation, review and activation passed')
"""

UNTRUSTED = """
import urllib.error
import urllib.request

base = 'http://172.30.32.3:8099'
headers = {'X-Forwarded-For': '172.30.32.2', 'X-Ingress-Path': '/api/hassio_ingress/spoof'}
try:
    urllib.request.urlopen(urllib.request.Request(base + '/', headers=headers), timeout=5)
except urllib.error.HTTPError as error:
    assert error.code in (400,403), error.code
else:
    raise AssertionError('Untrusted peer was admitted')
"""

PERMISSIONS = """
from pathlib import Path
from zoneinfo import ZoneInfo

workers = []
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():
        continue
    try:
        arguments = (proc / 'cmdline').read_bytes().split(bytes(1))
    except (FileNotFoundError, PermissionError):
        continue
    if b'app.server' in arguments:
        workers.append(proc)
assert len(workers) == 1, workers
worker = workers[0]
assert (worker / 'status').read_text().split('Uid:')[1].split()[0] == '10001'
assert Path('/data/app').stat().st_uid == 10001
assert Path('/data/app').stat().st_mode & 0o777 == 0o700
assert (worker / 'environ').read_bytes().find(b'SUPERVISOR_TOKEN=') < 0
assert ZoneInfo('Europe/London').key == 'Europe/London'
"""


def run(image, platform):
    identifier = "coach-smoke-" + uuid.uuid4().hex[:12]
    service = identifier + "-service"
    network = identifier + "-network"
    volume = identifier + "-volume"
    platform_flags = ["--platform", platform] if platform else []
    try:
        docker("network", "create", "--internal", "--subnet", "172.30.32.0/24", network)
        docker("volume", "create", volume)
        docker(
            "run", "--detach", "--init", "--name", service, *platform_flags,
            "--network", network, "--ip", "172.30.32.3",
            "--mount", f"type=volume,source={volume},target=/data",
            "--env", "SUPERVISOR_TOKEN=synthetic-must-not-reach-worker",
            image,
        )
        ports = docker(
            "inspect", "--format", "{{json .HostConfig.PortBindings}}", service,
            capture_output=True, text=True,
        )
        assert ports.stdout.strip() in ("{}", "null"), ports.stdout
        for ip, probe in (("172.30.32.2", TRUSTED), ("172.30.32.4", UNTRUSTED)):
            docker(
                "run", "--rm", *platform_flags, "--network", network, "--ip", ip,
                "--mount", f"type=volume,source={volume},target=/smoke-data",
                "--entrypoint", "python", image, "-c", probe, "create",
            )
        docker("exec", "--user", "10001:10001", service, "python", "-c", PERMISSIONS)
        docker("restart", service)
        docker("run", "--rm", *platform_flags, "--network", network, "--ip", "172.30.32.4",
            "--mount", f"type=volume,source={volume},target=/smoke-data",
            "--entrypoint", "python", image, "-c", BRIDGE)
        docker(
            "run", "--rm", *platform_flags, "--network", network, "--ip", "172.30.32.2",
            "--mount", f"type=volume,source={volume},target=/smoke-data",
            "--entrypoint", "python", image, "-c", TRUSTED, "verify",
        )
        docker("run", "--rm", *platform_flags, "--network", network, "--ip", "172.30.32.4",
            "--mount", f"type=volume,source={volume},target=/smoke-data", "--entrypoint", "python", image, "-c", BRIDGE, "rotated")
        docker("run", "--rm", *platform_flags, "--network", network, "--ip", "172.30.32.2",
            "--mount", f"type=volume,source={volume},target=/smoke-data", "--entrypoint", "python", image, "-c", TRUSTED, "revoke")
        docker("run", "--rm", *platform_flags, "--network", network, "--ip", "172.30.32.4",
            "--mount", f"type=volume,source={volume},target=/smoke-data", "--entrypoint", "python", image, "-c", BRIDGE, "revoked")
        docker("stop", service)
        docker("run", "--rm", *platform_flags, "--network", network, "--user", "10001:10001",
            "--mount", f"type=volume,source={volume},target=/data", "--entrypoint", "python", image, "-c", RESTORE)
        docker("run", "--rm", *platform_flags, "--network", network, "--user", "10001:10001",
            "--mount", f"type=volume,source={volume},target=/data", "--entrypoint", "python", image, "-c", UPGRADE)
        print(f"Container smoke passed for {platform or 'native architecture'}")
    except Exception:
        subprocess.run(["docker", "logs", service], check=False)
        raise
    finally:
        cleanup("rm", "-f", service)
        cleanup("volume", "rm", volume)
        cleanup("network", "rm", network)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("--platform", choices=("linux/amd64", "linux/arm64"))
    arguments = parser.parse_args()
    run(arguments.image, arguments.platform)
