"""One approved Windows GPU observation. No model, endpoint, project files or persisted identifiers."""
import contextlib
import json
import os
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from agent.win_guard import GuardError, Reservation, desktop_report, protect, read_resources, require_cuda, smi
from agent.win_pdh import Unavailable, activity, creation_times, sample


TYPES={'C':'compute','G':'graphics','M':'mps','M+C':'mps','C+G':'mixed'}


def pid_of(text):
    if not re.fullmatch('[1-9][0-9]{0,9}',text) or int(text)>0xffffffff:
        raise Unavailable('lists')
    return int(text)


def inventory(raw,apps,report=None):
    try:
        cards=ET.fromstring(raw).findall('gpu')
    except ET.ParseError:
        raise Unavailable('xml') from None
    if len(cards)!=1 or cards[0].findtext('driver_model/current_dm')!='WDDM':
        raise Unavailable('wddm')
    card=cards[0]
    bus=card.findtext('pci/pci_bus_id') or card.get('id','')
    match=re.fullmatch(r'0{4,8}:([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2})\.([0-7])',bus)
    if not match:
        raise Unavailable('adapter')
    pci=tuple(int(v,16) for v in match.groups())
    processes=card.find('processes')
    if processes is None or (processes.text or '').strip():
        raise Unavailable('xml')
    counts=dict(compute=0,graphics=0,mps=0,mixed=0,unknown=0)
    seen={}
    for item in processes:
        if item.tag!='process_info':
            raise Unavailable('xml')
        pid=pid_of(item.findtext('pid','').strip())
        if pid in seen:
            raise Unavailable('lists')
        kind=item.findtext('type','').strip()
        seen[pid]=kind
        counts[TYPES.get(kind,'unknown')]+=1
    if report is not None:
        report['types']=counts
    if counts['unknown']:
        raise Unavailable('types')
    ids=[pid_of(row.strip()) for row in apps.strip().splitlines()]
    if len(set(ids))!=len(ids) or set(ids)!={p for p,t in seen.items() if t!='G'}:
        raise Unavailable('lists')
    return pci,seen


def observe(lease):
    lease.check()
    snapshot,apps=read_resources()
    report=desktop_report(snapshot)
    report.update(activity='unknown',samples=0)
    try:
        lease.check()
        pci,seen=inventory(smi('xml'),apps,report)
        targets={p for p,t in seen.items() if t!='G'}
        if not targets:
            report['activity']='empty'
            return report
        # Access failures are never counted as inactivity. Keep any usable coverage visible.
        before=creation_times(targets)
        frames=sample(lease.check)
        report['samples']=3
        after=creation_times(targets)
        lease.check()
        end_apps=smi('compute-apps=pid')
        end_pci,end_seen=inventory(smi('xml'),end_apps)
        if pci!=end_pci:
            raise Unavailable('changed')
        stable={p for p,start in before.items() if after.get(p)==start and end_seen.get(p)==seen[p]}
        changed=seen!=end_seen or before!=after
        if not stable:
            raise Unavailable('changed' if changed else 'identity')
        valid,active=activity(frames,stable,pci,report)
        if changed:
            raise Unavailable('changed')
        report.update(covered=len(valid),active=len(active))
        if set(before)!=targets:
            raise Unavailable('identity')
        if valid!=targets:
            raise Unavailable('coverage')
        report['activity']='observed' if active else 'quiet'
    except Unavailable as exc:
        report['note']=str(exc)
    except GuardError as exc:
        if 'lost' in exc.report['reasons']:
            raise
        report['note']='lists'
    except (OSError,AttributeError,ValueError):
        report['note']='counter'
    return report


def main():
    require_cuda()
    if (os.environ.get('QAGENT_GPU_DIAGNOSTIC')!='1' or sys.platform!='win32' or sys.maxsize<=2**32
            or json.loads(sys.stdin.buffer.readline(64))!={'op':'diagnose'}):
        raise GuardError('permission')
    protect()
    with contextlib.closing(Reservation()) as lease:
        lease.acquire()
        result=observe(lease)
        lease.check()
    return {'diagnostic':result}


if __name__=='__main__':
    try:
        output=main()
    except GuardError as exc:
        output={'gpuBlock':exc.report}
    except Exception:
        output={'error':'Windows GPU 진단을 중단했습니다. 실행 권한과 다른 세션을 확인하세요.'}
    print(json.dumps(output),flush=True)
