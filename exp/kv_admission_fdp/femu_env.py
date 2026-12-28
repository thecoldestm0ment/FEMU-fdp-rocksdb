#!/usr/bin/env python3
"""Check and start an isolated FDP FEMU VM. No sudo or storage writes in check/preflight."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
MiB = 1 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_config(path=HERE / 'config.json'):
    return json.loads(Path(path).read_text())


def geometry_summary(c):
    g, f, gc, io = (c[k] for k in ('geometry', 'fdp', 'gc', 'io'))
    require(c['schema_version'] == 1, 'Unsupported config schema')
    require(all(isinstance(v, int) and v > 0 for v in g.values()), 'Invalid geometry')
    page = g['secsz'] * g['secs_per_pg']
    ru = page * g['pgs_per_blk'] * g['nchs'] * g['luns_per_ch'] * g['pls_per_lun']
    raw = ru * g['blks_per_pl']
    logical = g['devsz_mb'] * MiB
    require(f['nrg'] == 1 and f['nru'] == g['blks_per_pl'], 'Expected one RG, one RU per line')
    require(f['isolation_mode'] == 2 and f['nruh'] == 3, 'Pinned fork requires three all-II RUHs')
    require(f['namespace_phls'] == [0, 1] and f['gc_ruh'] == 2, 'Wrong data/GC handle layout')
    bg, high = gc['gc_thres_pcent'], gc['gc_thres_pcent_high']
    require(0 < bg <= high < 100 and gc['gc_strategy'] == 0, 'Invalid GC settings')
    bg_free = (100-bg)*f['nru']//100
    forced_free = max(1, (100-high)*f['nru']//100)
    require(logical <= (f['nru']-f['nruh']-forced_free)*ru, 'Namespace exceeds FDP capacity reserve')
    chunk, cmd = io['chunk_bytes'], io['command_bytes']
    require(chunk > 0 and cmd > 0 and chunk % cmd == 0 and cmd % page == 0, 'Unaligned I/O')
    require(logical % chunk == 0 and ru % chunk == 0 and io['queue_depth'] == 1, 'Invalid chunk/QD')
    require(c['vm']['vcpus'] > 0 and c['vm']['memory_mib'] > 0 and 1024 <= c['vm']['ssh_port'] <= 65535, 'Invalid VM settings')
    return {'page_bytes': page, 'ru_bytes': ru, 'physical_bytes': raw,
            'logical_bytes': logical, 'ru_count': f['nru'],
            'op_fraction_of_raw': (raw-logical)/raw,
            'op_fraction_of_logical': (raw-logical)/logical,
            'bg_free_ru': bg_free, 'forced_free_ru': forced_free,
            'chunks': logical//chunk, 'commands_per_chunk': chunk//cmd}


def device_args(c):
    geometry_summary(c)
    f = c['fdp']
    subsystem = {'id':'fdpss', 'nqn':'fdpss', 'fdp':'on', 'fdp.nruh':f['nruh'],
                 'fdp.nrg':f['nrg'], 'fdp.nru':f['nru'], 'fdp.isolation_mode':f['isolation_mode']}
    dev = {'id':'femu0', 'femu_mode':1, 'subsys':'fdpss', 'namespaces':1,
           **c['geometry'], **c['gc'], **c['nand_latency_ns'],
           'namespace_phls':':'.join(map(str,f['namespace_phls'])),
           'fdp_trim_erase_all':0, 'vwc':0, 'op_pcent':0, 'serial':c['vm']['serial']}
    def encode(name, values):
        require(all(',' not in str(v) for v in values.values()), 'Comma in QEMU option')
        return name + ',' + ','.join(f'{k}={v}' for k,v in values.items())
    return encode('femu-subsys',subsystem), encode('femu',dev)


def run_text(args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=30, check=True)
    return proc.stdout


def prop_names(output):
    # QEMU -device TYPE,help prints property=<type> entries (sometimes TYPE.property).
    return {m.group(1) for m in re.finditer(r'^\s*(?:femu(?:-subsys)?\.)?([\w.-]+)=',output,re.M)}


def preflight(c, binary, image, qemu_img):
    run_text(['git','-C',str(HERE),'merge-base','--is-ancestor',c['source_base'],'HEAD'])
    run_text(['git','-C',str(HERE),'diff','--exit-code',c['source_base'],'--','hw/femu'])
    require(not run_text(['git','-C',str(HERE),'status','--porcelain','--untracked-files=all','--','hw/femu']).strip(),
            'FEMU source has uncommitted changes')
    binary = Path(binary).expanduser().resolve(strict=True)
    image = Path(image).expanduser().resolve(strict=True)
    qemu_img = Path(qemu_img).expanduser().resolve(strict=True)
    require(binary.is_file() and os.access(binary,os.X_OK), 'FEMU binary not executable')
    require(qemu_img.is_file() and os.access(qemu_img,os.X_OK), 'qemu-img not executable')
    require(image.is_file() and os.access(image,os.R_OK), 'Guest image must be a readable regular file')
    require(os.path.exists('/dev/kvm') and os.access('/dev/kvm',os.R_OK|os.W_OK),
            'No permitted KVM access; use an authorized host, do not use sudo or change permissions')
    info=json.loads(run_text([str(qemu_img),'info','--output=json',str(image)]))
    require(info.get('format') == 'qcow2', 'Guest image must be qcow2')
    for arg in device_args(c):
        device, *props = arg.split(',')
        available=prop_names(run_text([str(binary),'-device',device+',help']))
        needed={p.split('=',1)[0] for p in props} - {'id'}
        require(needed <= available, f'{device} missing properties: {sorted(needed-available)}')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',c['vm']['ssh_port']))
    return binary, image, qemu_img


def command(c,binary,overlay,qmp,run_id):
    require(',' not in str(overlay) and ',' not in str(qmp), 'QEMU paths cannot contain commas')
    require(len(os.fsencode(qmp)) <= 100, 'QMP socket path too long; choose a shorter run path')
    sub, dev = device_args(c)
    vm = c['vm']
    return [str(binary),'-name','FEMU-KV-PILOT','-uuid',run_id,
            '-enable-kvm','-cpu','host','-smp',str(vm['vcpus']),'-m',str(vm['memory_mib']),
            '-device',sub,'-device','virtio-scsi-pci,id=scsi0',
            '-device','scsi-hd,drive=hd0','-drive',f'file={overlay},if=none,aio=native,cache=none,format=qcow2,id=hd0',
            '-device',dev,'-netdev',f'user,id=net0,hostfwd=tcp:127.0.0.1:{vm["ssh_port"]}-:22',
            '-device','virtio-net-pci,netdev=net0','-nographic','-qmp',f'unix:{qmp},server=on,wait=off']


def sha256(path):
    h=hashlib.sha256()
    with open(path,'rb') as stream:
        for chunk in iter(lambda:stream.read(MiB),b''):
            h.update(chunk)
    return h.hexdigest()


def launch(c,binary,image,qemu_img,run_dir):
    run_dir=Path(run_dir).expanduser().resolve()
    require(not run_dir.exists(), f'Refusing to reuse run directory: {run_dir}')
    run_id=str(uuid.uuid4())
    overlay=run_dir/'guest-overlay.qcow2'; qmp=run_dir/'qmp.sock'
    cmd=command(c,binary,overlay,qmp,run_id)
    # Only create an overlay. The existing guest image is read-only backing;
    # no rm, format, passthrough of host disks, or sudo.
    run_dir.mkdir(parents=True,exist_ok=False,mode=0o700)
    subprocess.run([str(qemu_img),'create','-f','qcow2','-F','qcow2','-b',str(image),str(overlay)],check=True)
    env=os.environ.copy()
    for key in ('FEMU_MBE_FILE','FEMU_MBE_INTERLEAVE','FEMU_FDP_DEBUG','FEMU_EXP_LOG','FEMU_SECRET'):
        env.pop(key,None)
    manifest={'run_uuid':run_id,'source_commit':run_text(['git','-C',str(HERE),'rev-parse','HEAD']).strip(),
              'femu_binary_sha256':sha256(binary),'base_guest_image':str(image),'config':c,'argv':cmd,
              'storage_backend':'fresh anonymous memory','state':'launch_attempted'}
    (run_dir/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(f'Run UUID: {run_id}\nQMP: {qmp}\nGuest SSH port: {c["vm"]["ssh_port"]}',flush=True)
    return subprocess.run(cmd,env=env).returncode


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['check','preflight','launch'])
    parser.add_argument('--config',type=Path,default=HERE/'config.json')
    parser.add_argument('--femu-bin',default=os.getenv('FEMU_BIN'))
    parser.add_argument('--guest-image',default=os.getenv('FEMU_GUEST_IMAGE'))
    parser.add_argument('--qemu-img',default=os.getenv('QEMU_IMG'))
    parser.add_argument('--run-dir',type=Path)
    args=parser.parse_args()
    try:
        c=load_config(args.config)
        print(json.dumps(geometry_summary(c),indent=2),flush=True)
        if args.mode=='check':
            print('\n'.join(device_args(c))); return 0
        require(args.femu_bin and args.guest_image, '--femu-bin and --guest-image required')
        img=args.qemu_img or str(Path(args.femu_bin).expanduser().parent/'qemu-img')
        binary,image,qemu_img=preflight(c,args.femu_bin,args.guest_image,img)
        print('Host preflight PASS (no VM started)',flush=True)
        if args.mode=='launch':
            require(args.run_dir is not None,'--run-dir required for launch (must not exist)')
            return launch(c,binary,image,qemu_img,args.run_dir)
        return 0
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as exc:
        print(f'FAIL: {exc}',file=sys.stderr); return 1


if __name__=='__main__':
    sys.exit(main())
