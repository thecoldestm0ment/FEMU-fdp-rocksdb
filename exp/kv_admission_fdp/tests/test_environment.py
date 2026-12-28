import copy
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import femu_env as env
import guest_check as guest


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.c=env.load_config()

    def test_geometry(self):
        s=env.geometry_summary(self.c)
        self.assertEqual(s['physical_bytes'],2<<30)
        self.assertEqual(s['logical_bytes'],1536<<20)
        self.assertEqual(s['ru_bytes'],16<<20)
        self.assertEqual(s['page_bytes'],4096)
        self.assertEqual((s['bg_free_ru'],s['forced_free_ru']),(12,6))
        self.assertEqual(s['chunks'],1536)
        self.assertEqual(s['commands_per_chunk'],8)
        self.assertEqual(s['op_fraction_of_raw'],.25)

    def test_invalid_geometry(self):
        for section,key,value in [('fdp','nru',127),('geometry','devsz_mb',2048),
                                  ('fdp','namespace_phls',[0,2]),('fdp','isolation_mode',0),
                                  ('io','command_bytes',3),('gc','gc_thres_pcent',99)]:
            with self.subTest(key=key):
                c=copy.deepcopy(self.c); c[section][key]=value
                with self.assertRaises(ValueError): env.geometry_summary(c)

    def test_launch_options(self):
        sub,dev=env.device_args(self.c)
        self.assertIn('fdp.nruh=3',sub)
        self.assertIn('fdp.isolation_mode=2',sub)
        self.assertIn('namespace_phls=0:1',dev)
        self.assertIn('fdp_trim_erase_all=0',dev)
        self.assertIn('op_pcent=0',dev)
        cmd=env.command(self.c,'/bin/femu',Path('/tmp/guest.qcow2'),Path('/tmp/qmp.sock'),'uuid')
        self.assertNotIn('sudo',cmd)
        self.assertIn('user,id=net0,hostfwd=tcp:127.0.0.1:18080-:22',cmd)

    def test_reject_existing_run(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                env.launch(self.c,Path('/bin/false'),Path('/tmp/base'),Path('/bin/false'),Path(directory))

    def test_reject_comma_in_path(self):
        with self.assertRaises(ValueError):
            env.command(self.c,'femu',Path('/tmp/bad,path'),Path('/tmp/qmp.sock'),'uuid')

    def test_property_help_parser(self):
        self.assertEqual(env.prop_names('femu-subsys.fdp.nruh=<uint16>\n  fdp.nrg=<uint16>\n    femu.devs z=bad\n'),{'fdp.nruh','fdp.nrg'})

    def test_good_guest_logs(self):
        u,s,f=fixtures()
        self.assertEqual(guest.decode_and_check(self.c,u,s,f)['placement'],[(0,0),(1,1)])

    def test_guest_rejects_nonzero_writes(self):
        u,s,f=fixtures(1)
        with self.assertRaises(ValueError): guest.decode_and_check(self.c,u,s,f)

    def test_guest_rejects_bad_pid(self):
        u,s,f=fixtures(bad_pid=True)
        with self.assertRaises(ValueError): guest.decode_and_check(self.c,u,s,f)

    def test_guest_rejects_truncated_log(self):
        u,s,f=fixtures()
        with self.assertRaises(ValueError): guest.decode_and_check(self.c,u[:64],s,f)

    def test_guest_rejects_pi(self):
        u,s,f=fixtures(pi=True)
        with self.assertRaises(ValueError): guest.decode_and_check(self.c,u,s,f)


def fixtures(written=0,bad_pid=False,pi=False):
    usage=struct.pack('<HHIQQQ32x',2,3,4096,0,1536<<20,0)+struct.pack('<QQQ8x',written,written,0)+bytes(64)
    status=bytearray(80); struct.pack_into('<H',status,14,2)
    struct.pack_into('<HH',status,16,0,0); struct.pack_into('<HH',status,48,1,2 if bad_pid else 1)
    configs=bytearray(92); struct.pack_into('<HBBIH',configs,16,76,0,0,1,3)
    for i in range(3): configs[80+4*i]=2 if pi else 1
    return usage,bytes(status),bytes(configs)


if __name__=='__main__': unittest.main()
