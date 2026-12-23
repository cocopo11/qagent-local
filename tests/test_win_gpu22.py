"""Offline guard regression and Windows engine replay. No live device access."""
import ctypes
from contextlib import closing,redirect_stdout
from io import BytesIO,StringIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock,patch

from agent.execution import ExecutionDisabled
from agent import win_diagnose as diag,win_guard as guard,win_pdh as pdh,win_model as model
from agent.win_model import Session

DEVICE='NVIDIA GeForce RTX 5090,32607,2971,29217,5'
DISK=2013<<30
APPS='123456\n234567'
PCI=(1,0,0)


def xml(rows=((123456,'C+G'),(234567,'C+G'))):
    body=''.join(f'<process_info><pid>{pid}</pid><type>{kind}</type>'
                 '<process_name>private-path</process_name></process_info>' for pid,kind in rows)
    return ('<nvidia_smi_log><gpu id="00000000:01:00.0"><driver_model><current_dm>WDDM</current_dm>'
            '</driver_model><processes>'+body+'</processes></gpu></nvidia_smi_log>')


def frame(rate=0):
    template='pid_{}_luid_0x00000000_0x000001fe_phys_0_eng_{}_engtype_{}'
    return [(template.format(123456,1,'Compute_0'),0,rate),
            (template.format(234567,4,'CUDA'),1,0),
            (template.format(123456,0,'3D'),0,80),
            (template.format(345678,1,'Compute_0'),0,30)]


class WindowsGuard(unittest.TestCase):
    def test_offline_denied_before_windows_api(self):
        with patch.dict(os.environ,QAGENT_CPU_ONLY='1'),patch('subprocess.Popen') as spawn:
            for call in [guard.check_windows,guard.DesktopReservation().start,diag.main,lambda:pdh.sample(Mock()),lambda:pdh.creation_times({1}),
                         lambda:pdh.adapter_address((1,2)),lambda:guard.smi('xml')]:
                with self.assertRaises(ExecutionDisabled):
                    call()
            spawn.assert_not_called()

    def test_all_thresholds_and_no_override(self):
        snapshot=guard.assess(DEVICE,'\n'.join(str(n) for n in range(1,35)),20200,DISK)
        self.assertEqual(snapshot['reasons'],['apps'])
        self.assertEqual(snapshot['apps'],34)
        with self.assertRaises(guard.GuardError) as ctx:
            guard.enforce(snapshot)
        self.assertIs(ctx.exception.report,snapshot)
        guard.validate_resources(DEVICE,'',20200,DISK)
        fail=guard.assess('RTX 5090,32607,5500,26999,20','123456',10999,15<<30)
        self.assertEqual(fail['reasons'],['apps','free','used','util','ram','disk'])
        self.assertNotIn('123456',json.dumps(fail))
        guard.validate_resources('RTX 5090,32607,5499,27000,19','',11000,(15<<30)+1)

    def test_bad_driver_data_cannot_grant(self):
        for raw in ['N/A','0','private-path','-4','7\nbad-data','4294967296','7\n 7']:
            with self.assertRaises(guard.GuardError) as ctx:
                guard.validate_resources(DEVICE,raw,20200,DISK)
            self.assertEqual(ctx.exception.report['reasons'],['appQuery'])
        for raw in [DEVICE+'\n'+DEVICE,DEVICE.replace('5090','4090'),DEVICE.replace('2971','N/A')]:
            with self.assertRaises(guard.GuardError):
                guard.validate_resources(raw,'',20200,DISK)

    def test_lock_denial_and_busy_are_distinct_and_prevent_queries(self):
        for result,code in [(b'busy','other'),(b'conflict','lock'),(b'scan','scan'),(b'','wsl')]:
            lease=guard.Reservation()
            proc=Mock(stdin=BytesIO(),stdout=BytesIO(result+b'\n'))
            with patch.dict(os.environ,SystemRoot='C:/Windows'),patch.object(guard,'require_cuda'),\
                    patch.object(guard.subprocess,'CREATE_NO_WINDOW',0,create=True),\
                    patch.object(guard.subprocess,'Popen',return_value=proc),patch.object(guard,'check_windows') as check:
                with self.assertRaises(guard.GuardError) as ctx:
                    lease.start()
                lease.close()
                self.assertEqual(ctx.exception.report['reasons'],[code])
                check.assert_not_called()
                self.assertTrue(proc.stdin.closed and proc.stdout.closed)

    def test_startup_never_uses_diagnostic_to_bypass_guard(self):
        with patch('agent.win_model.require_execution'),patch('agent.win_model.require_cuda'),\
                patch('agent.win_model.protect'),patch.object(guard.Reservation,'acquire'),\
                patch.object(guard.Reservation,'check'),patch.object(guard,'read_resources',
                    return_value=(guard.assess(DEVICE,APPS,20200,DISK),APPS)),patch('subprocess.Popen') as spawn:
            with self.assertRaises(guard.GuardError):
                Session().start(dict(profile='cuda',dll_names=[],exe=str(Path('missing')/'app.exe')))
            spawn.assert_not_called()

    def test_no_implicit_diagnostic(self):
        with patch.object(diag,'require_cuda'),patch.dict(os.environ,QAGENT_GPU_DIAGNOSTIC='0'),\
                patch.object(diag,'protect') as job:
            with self.assertRaises(guard.GuardError):
                diag.main()
            job.assert_not_called()


class WindowsDesktop(unittest.TestCase):
    def test_valid_counts_never_authorize_research_or_require_diagnostics(self):
        for count in [0,1,34,128]:
            rows='\n'.join(map(str,range(1,count+1)))
            snapshot=guard.assess('RTX 5090,32607,2762,29426,1',rows,16821,2061440<<20)
            with patch.object(guard.Reservation,'acquire'),patch.object(guard.Reservation,'check'),\
                    patch.object(guard,'read_resources',return_value=(snapshot,rows)),\
                    patch.object(diag,'observe') as observe,patch('subprocess.Popen') as spawn:
                guard.DesktopReservation().start()
                if count:
                    with self.assertRaises(guard.GuardError):
                        guard.Reservation().start()
                else:
                    guard.Reservation().start()
                self.assertEqual(snapshot['reasons'],['apps'] if count else [])
                self.assertEqual(guard.desktop_report(snapshot)['apps'],count)
                observe.assert_not_called()
                spawn.assert_not_called()

    def test_only_a_valid_app_count_becomes_advisory(self):
        for raw in ['N/A','0','not-a-pid','7\n7','4294967296','1\n-2']:
            report=guard.desktop_report(guard.assess(DEVICE,raw,20200,DISK))
            self.assertEqual(report['reasons'],['appQuery'])
            with self.assertRaises(guard.GuardError):
                guard.enforce(report)
        bad=guard.assess('RTX 5090,32607,5500,26999,20',APPS,10999,15<<30)
        with patch.object(guard.Reservation,'acquire'),patch.object(guard.Reservation,'check'),\
                patch.object(guard,'read_resources',return_value=(bad,APPS)),self.assertRaises(guard.GuardError) as e:
            guard.DesktopReservation().start()
        self.assertEqual(e.exception.report['reasons'],['free','used','util','ram','disk'])
        self.assertNotIn('123456',json.dumps(e.exception.report))
        for reason in ['lock','other','scan','wsl','lost','appQuery','smi','device','unreadable','system']:
            with patch.object(guard.Reservation,'acquire',side_effect=guard.GuardError(reason)),\
                    patch.object(guard,'read_resources') as read,self.assertRaises(guard.GuardError) as e:
                guard.DesktopReservation().start()
            read.assert_not_called()
            self.assertEqual(e.exception.report['reasons'],[reason])

    def test_only_current_consent_selects_desktop(self):
        info=dict(pin='hash',profile='cuda')
        old=dict(start='hash',profile='cuda')
        approved=dict(old,gpuPolicy='desktop-v1')
        for reply in [old,dict(approved,start='other'),dict(approved,profile='cpu'),
                      dict(approved,skipChecks=True),dict(approved,gpuPolicy='off'),approved]:
            with patch.object(model,'require_execution'),patch.object(model.sys,'platform','win32'),\
                    patch.object(model,'inspect_files',return_value=info),patch.object(model,'receive',side_effect=[{},reply]),\
                    patch.object(model,'Session') as create,redirect_stdout(StringIO()):
                if reply==approved:
                    model.main()
                    create.assert_called_once_with(guard.DesktopReservation)
                    create.return_value.serve.assert_called_once_with(info)
                    create.return_value.close.assert_called_once()
                else:
                    with self.assertRaises(ValueError):
                        model.main()
                    create.assert_not_called()

    def test_desktop_runs_through_mock_placement_and_one_token_probe_with_34_entries(self):
        s=Session(guard.DesktopReservation)
        info=dict(profile='cuda',dll_names=[],exe='missing/app.exe',model='mock.gguf')
        rows='\n'.join(map(str,range(1,35)))
        snapshot=guard.assess('RTX 5090,32607,2762,29426,1',rows,16821,2061440<<20)
        child=Mock(stderr=BytesIO(b'offloaded 24/42 layers to GPU\n'))
        child.poll.return_value=None
        replies=[(200,{}),(401,None),(200,dict(data=[dict(id=s.alias)])),
                 (200,dict(model_path=info['model'])),
                 (200,dict(usage=dict(completion_tokens=1),choices=[dict(finish_reason='length')]))]
        with patch.dict(os.environ,SystemRoot='C:/Windows'),patch.object(model,'require_execution'),\
                patch.object(model,'require_cuda'),patch.object(model,'protect') as job,\
                patch.object(guard.Reservation,'acquire') as lock,patch.object(guard.Reservation,'check'),\
                patch.object(guard.Reservation,'watch') as watch,patch.object(guard.Reservation,'close') as release,\
                patch.object(guard,'read_resources',return_value=(snapshot,rows)),patch.object(diag,'observe') as diagcall,\
                patch.object(model.socket,'socket') as sock,patch.object(s,'http',side_effect=replies) as http,\
                patch.object(model.subprocess,'CREATE_NO_WINDOW',0,create=True),\
                patch.object(model.subprocess,'Popen',return_value=child) as spawn,closing(s):
            sock.return_value.__enter__.return_value.getsockname.return_value=('127.0.0.1',12345)
            self.assertEqual(s.start(info)['profile'],'cuda')
            job.assert_called_once()
            lock.assert_called_once()
            spawn.assert_called_once()
            cmd=spawn.call_args.args[0]
            self.assertEqual(cmd[cmd.index('--log-verbosity')+1],'4')
            self.assertNotIn('--log-file',cmd)
            self.assertEqual(cmd[cmd.index('-ngl')+1],'24')
            watch.assert_called_once_with(child)
            diagcall.assert_not_called()
            self.assertEqual(http.call_count,5)
            self.assertEqual(http.call_args.args[1]['max_tokens'],1)
        child.kill.assert_called_once()
        release.assert_called_once()

    def test_desktop_refuses_wsl_conflicts_before_sampling(self):
        for reply,reason in [(b'busy','other'),(b'conflict','lock'),(b'scan','scan')]:
            proc=Mock(stdin=BytesIO(),stdout=BytesIO(reply+b'\n'))
            with patch.dict(os.environ,SystemRoot='C:/Windows'),patch.object(guard,'require_cuda'),\
                    patch.object(guard.subprocess,'CREATE_NO_WINDOW',0,create=True),\
                    patch.object(guard.subprocess,'Popen',return_value=proc),patch.object(guard,'read_resources') as read,\
                    self.assertRaises(guard.GuardError) as e,closing(guard.DesktopReservation()) as lease:
                lease.start()
            self.assertEqual(e.exception.report['reasons'],[reason])
            read.assert_not_called()
            self.assertTrue(proc.stdin.closed and proc.stdout.closed)

    def test_oom_markers_and_private_data(self):
        for line in [b'CUDA error: out of memory',b'cudaMalloc failed: out of memory',
                     b'ggml_backend_cuda_buffer_type_alloc_buffer: failed to allocate 1 MiB',
                     b'failed to allocate buffer on CUDA0',b'cudaErrorMemoryAllocation']:
            self.assertTrue(model.cuda_oom(line))
        for line in [b'CPU out of memory',b'HTTP 500',b'CUDA0 buffer size = 42',b'out of memory']:
            self.assertFalse(model.cuda_oom(line))
        s=Session()
        s.child=Mock(stderr=BytesIO(b'private-path: CUDA error: out of memory\n'))
        s.child.poll.return_value=None
        s.child.kill.side_effect=lambda:setattr(s.child.poll,'return_value',1)
        s.guard=Mock()
        s.drain()
        s.child.kill.assert_called_once()
        with patch.object(s,'start',side_effect=ConnectionResetError()),self.assertRaises(guard.GuardError) as e:
            with closing(s):
                s.serve({})
        self.assertEqual(e.exception.report['reasons'],['oom'])
        self.assertNotIn('private-path',json.dumps(e.exception.report))
        s.child.kill.assert_called_once()
        s.guard.close.assert_called_once()

    def test_oom_during_inference_never_forwards_response_or_retries(self):
        s=Session()
        s.child=Mock()
        s.child.poll.return_value=None
        s.guard=Mock()
        s.port=12345
        request=[{'role':'system','content':'a'},{'role':'user','content':'b'}]
        out=StringIO()
        with patch.object(s,'start',return_value={'ready':True}),patch.object(model,'receive',return_value=request),\
                patch.object(model,'require_execution'),patch.object(model,'check_peer'),\
                patch('http.client.HTTPConnection') as connection,redirect_stdout(out):
            response=connection.return_value.getresponse.return_value
            response.status=500
            response.read.return_value=b'{"error":"secret CUDA error: out of memory"}'
            with self.assertRaises(guard.GuardError) as e,closing(s):
                s.serve({})
            self.assertEqual(e.exception.report['reasons'],['oom'])
            self.assertEqual(json.loads(out.getvalue()),{'ready':True})
            response.read.assert_called_once_with(8192)
            connection.return_value.request.assert_called_once()
            connection.return_value.close.assert_called_once()
        s.child.kill.assert_called_once()
        s.guard.close.assert_called_once()


class WindowsCounters(unittest.TestCase):
    def replay(self,frames=None,identities=None,last=None):
        ids={123456:1,234567:2}
        snapshot=guard.assess(DEVICE,APPS,20200,DISK)
        with patch.object(diag,'read_resources',return_value=(snapshot,APPS)),\
                patch.object(diag,'smi',side_effect=[xml(),APPS,last or xml()]),\
                patch.object(diag,'creation_times',side_effect=identities or [ids,ids]),\
                patch.object(diag,'sample',return_value=frames or [frame(),frame()]),\
                patch.object(pdh,'adapter_address',return_value=PCI):
            return diag.observe(Mock())

    def test_public_only_aggregates_and_graphics_is_not_compute(self):
        result=self.replay()
        self.assertEqual(result['activity'],'quiet')
        self.assertEqual(result['types']['mixed'],2)
        self.assertEqual(result['reasons'],[])
        self.assertEqual(result['active'],0)
        self.assertNotRegex(json.dumps(result),'123456|234567|private-path|001fe|<gpu')

    def test_rates_on_mapped_adapter_only(self):
        result=self.replay([frame(),frame(0.125)])
        self.assertEqual((result['activity'],result['active'],result['covered']),('observed',1,2))
        with patch.object(pdh,'adapter_address',return_value=(4,0,0)),self.assertRaises(pdh.Unavailable):
            pdh.activity([frame(),frame()],{123456},PCI)

    def test_incomplete_identity_or_reused_pid(self):
        a={123456:1}
        for before,after,why in [(a,a,'identity'),(a,{123456:2},'changed'),({},{},'identity')]:
            result=self.replay(identities=[before,after])
            self.assertEqual((result['activity'],result['note']),('unknown',why))
        self.assertEqual(self.replay(last=xml([(123456,'C'),(234567,'C+G')]))['note'],'changed')

    def test_malformed_unstable_or_missing_counter(self):
        for bad in [frame(float('nan')),frame(-1),frame(101),frame()[:1],frame()+frame(),
                    [('bad name',0,0)],[(frame()[0][0],3,0)]]:
            self.assertEqual(self.replay([frame(),bad])['activity'],'unknown')
        result=self.replay([frame()[:1],frame()[:1]])
        self.assertEqual((result['activity'],result['note'],result['covered']),('unknown','coverage',1))

    def test_wddm_and_type_consistency(self):
        report={}
        pci,_=diag.inventory(xml([(1,'C'),(2,'M'),(3,'M+C'),(4,'C+G'),(5,'G')]),'1\n2\n3\n4',report)
        self.assertEqual(pci,PCI)
        self.assertEqual(report['types'],dict(compute=1,mps=2,mixed=1,graphics=1,unknown=0))
        for payload in [xml().replace('WDDM','TCC'),xml([(1,'O')]),xml([(1,'G')]),'<invalid',
                        xml().replace('00000000:01','00000001:01'),xml([(123456,'C'),(123456,'G')])]:
            with self.assertRaises(pdh.Unavailable):
                diag.inventory(payload,APPS)

    def test_empty_list_skips_sampling(self):
        with patch.object(diag,'read_resources',return_value=(guard.assess(DEVICE,'',20200,DISK),'')),\
                patch.object(diag,'smi',return_value=xml([(123456,'G')])),patch.object(diag,'sample') as sample:
            self.assertEqual(diag.observe(Mock())['activity'],'empty')
            sample.assert_not_called()

    def test_missing_compute_is_not_low_utilization(self):
        gfx=[(frame()[0][0].replace('Compute_0','3D'),0,7),
             (frame()[1][0].replace('CUDA','Copy'),1,0)]
        result=self.replay([gfx,gfx])
        self.assertEqual((result['activity'],result['note'],result['covered']),('unknown','coverage',0))
        self.assertEqual(result['engines']['mapped'],2)
        groups=result['engines']['families']
        self.assertEqual(set(groups),{'3d','copy'})
        self.assertEqual(groups['3d'],dict(rows=2,targets=2,nodes=1,badStatus=0,badValue=0,duplicates=0,paired=1,busy=1))
        self.assertEqual(groups['copy']['busy'],0)
        self.assertEqual(result['reasons'],[])

    def test_unrelated_gpu_or_process_never_establishes_activity(self):
        other=(frame()[1][0].replace('001fe','001ff'),0,97)
        gfx=[frame()[2],frame()[3],other]
        with patch.object(pdh,'adapter_address',side_effect=lambda luid:PCI if luid[1]==0x1fe else (3,0,0)):
            trace={}
            result=pdh.activity([gfx,gfx],{123456,234567},PCI,trace)
        self.assertEqual(result,(set(),set()))
        self.assertEqual(trace['engines']['mapped'],1)
        groups=trace['engines']['families']
        self.assertEqual(set(groups),{'3d','compute'})
        self.assertEqual(groups['compute']['rows'],2)
        self.assertEqual(groups['compute']['targets'],0)

    def test_bad_status_value_and_duplicate_counts_are_separate(self):
        left=frame()
        rows=[(left[0][0],4,0),(left[1][0],0,float('nan')),left[2],left[2]]
        result=self.replay([rows,left])
        self.assertEqual(result['note'],'quality')
        groups=result['engines']['families']
        self.assertEqual(groups['compute']['badStatus'],1)
        self.assertEqual(groups['cuda']['badValue'],1)
        self.assertEqual(groups['3d']['duplicates'],1)
        self.assertNotIn('covered',result)

    def test_driver_labels_and_ids_never_escape(self):
        labels=['Copy_0','VideoDecode','VideoEncode_2','VideoProcessing','Overlay','Security',
                'other','Compute Engine - private','private_123456','CUDA_4','Compute0']
        rows=[(frame()[0][0].replace('eng_1_engtype_Compute_0',f'eng_{i}_engtype_{key}'),0,0)
               for i,key in enumerate(labels)]
        result=self.replay([rows,rows])
        groups=result['engines']['families']
        self.assertEqual(set(groups),{'copy','videodecode','videoencode','videoprocessing','overlay','security',
                                      'other','unconfirmed','unknown','cuda','compute'})
        self.assertNotRegex(json.dumps(result),'123456|private|001fe|engtype|pid_|luid_')
        self.assertEqual(result['covered'],1)
        self.assertEqual(result['activity'],'unknown')

    def test_process_turnover_and_engine_relabelling_are_inconclusive(self):
        changed=self.replay(identities=[{123456:1,234567:2},{123456:1,234567:3}])
        self.assertEqual((changed['note'],changed['engines']['identified']),('changed',1))
        old=frame()
        new=[(old[0][0].replace('Compute_0','CUDA'),0,0),*old[1:]]
        self.assertEqual(self.replay([old,new])['note'],'quality')

    def test_completely_missing_samples_are_not_idle(self):
        for frames in [[],[[]],[[],[]]]:
            with self.assertRaises(pdh.Unavailable):
                pdh.activity(frames,{1},PCI)
        frames=[frame(),frame()]
        with patch.object(pdh,'adapter_address',return_value=PCI):
            valid,active=pdh.activity(frames,{123456,234567},PCI)
        self.assertEqual(valid,{123456,234567})
        self.assertFalse(active)

    def test_counter_driver_collects_three_samples_and_closes(self):
        for status in (0,1):
            dll=Mock()
            dll.PdhOpenQueryW.return_value=0
            dll.PdhAddEnglishCounterW.return_value=0
            dll.PdhCollectQueryData.return_value=status
            with patch.object(pdh,'require_cuda'),patch.object(ctypes,'WinDLL',create=True,return_value=dll),\
                    patch.object(pdh,'formatted',return_value=frame()),patch.object(pdh.time,'sleep') as sleep:
                if status:
                    with self.assertRaises(pdh.Unavailable):
                        pdh.sample(Mock())
                else:
                    self.assertEqual(len(pdh.sample(Mock())),2)
                    self.assertEqual(dll.PdhCollectQueryData.call_count,3)
                    self.assertEqual(sleep.call_count,2)
                dll.PdhCloseQuery.assert_called_once()
