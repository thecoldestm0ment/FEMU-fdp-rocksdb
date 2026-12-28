#!/usr/bin/env python3
"""Read-only verification of the new emulated FDP namespace; sends no writes or TRIMs."""
import argparse
import json
from pathlib import Path
import re
import stat
import subprocess
import sys

from femu_env import HERE, geometry_summary, load_config, require
# Reuse the existing fork's tested binary-log decoders, not a second interpretation.
sys.path.insert(0,str(HERE.parent/'fdp_pilot'))
from pilot import parse_femu_usage,parse_ruh_status,parse_fdp_configs,read_lba_bytes


def decode_and_check(c, usage_blob, status_blob, configs_blob):
    s=geometry_summary(c)
    usage=parse_femu_usage(usage_blob)
    placement=parse_ruh_status(status_blob)
    types=parse_fdp_configs(configs_blob)
    require(usage['capacity_bytes']==s['logical_bytes'],'C1h namespace capacity mismatch')
    require(len(usage['ruhs'])==c['fdp']['nruh'],'C1h RUH count mismatch')
    require(sorted(placement)==[(0,0),(1,1)],f'Unexpected PID-to-RUH mapping: {placement}')
    require(types==[1,1,1],f'Expected all-II RUHs, found {types}')
    require(usage['invalid_pid_cmds']==0,'Missing/invalid PID counter or nonzero invalid PID writes')
    require(usage['valid_bytes']==0 and all(h==m==l==0 for _,h,m,l in usage['ruhs']),
            'Namespace is not pristine; start a fresh VM, do not reset the device')
    return {'usage':usage,'placement':placement,'ruh_types':types}


def get(*args):
    return subprocess.run(args,capture_output=True,check=True,timeout=30).stdout


def verify(device,c):
    s=geometry_summary(c)
    require(re.fullmatch(r'/dev/nvme\d+n\d+',device) is not None,'Specify an exact NVMe namespace /dev/nvmeXnY')
    require(stat.S_ISBLK(Path(device).stat().st_mode),'Not a block device')
    ctrl=json.loads(get('nvme','id-ctrl',device,'-o','json'))
    require(ctrl.get('sn','').strip()==c['vm']['serial'],'Serial mismatch: not this pilot FEMU device')
    info=json.loads(get('lsblk','-J','-o','PATH,TYPE,MOUNTPOINTS',device))['blockdevices']
    require(len(info)==1 and info[0]['type']=='disk' and not info[0].get('children') and
            not any(info[0].get('mountpoints') or []),'Namespace has partitions or mounts')
    sysfs=Path('/sys/class/block')/Path(device).name
    capacity=int((sysfs/'size').read_text())*512
    lba=read_lba_bytes(device)
    require(capacity==s['logical_bytes'],'Unexpected Linux namespace capacity')
    require(lba>0 and s['page_bytes']%lba==0 and c['io']['command_bytes']%lba==0,'LBA alignment mismatch')
    usage=get('nvme','get-log',device,'--log-id=0xc1','--log-len=4096','--raw-binary')
    status=get('nvme','fdp','status',device,'-b')
    configs=get('nvme','fdp','configs',device,'-e','1','-b')
    return {'device':device,'serial':ctrl['sn'].strip(),'model':ctrl.get('mn','').strip(),
            'lba_bytes':lba,'capacity_bytes':capacity,**decode_and_check(c,usage,status,configs)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('device'); p.add_argument('--config',type=Path,default=HERE/'config.json')
    a=p.parse_args()
    try:
        print(json.dumps(verify(a.device,load_config(a.config)),indent=2))
        print('Guest read-only check PASS'); return 0
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(f'FAIL: {exc}',file=sys.stderr); return 1


if __name__=='__main__':
    sys.exit(main())
