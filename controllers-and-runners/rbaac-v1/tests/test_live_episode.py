import unittest, tempfile, json
from pathlib import Path
from rbaac_v1.live_episode import consume_new,run
from rbaac_v1.online_slo import stamp
from datetime import datetime,timezone
class LiveEpisodeTests(unittest.TestCase):
    def test_incremental_partial_line(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'live.jsonl';p.write_bytes(b'{"request_id":"a"}\n{"request_')
            r,offset,pending=consume_new(p,0)
            self.assertEqual(len(r),1)
            with p.open('ab') as f:f.write(b'id":"b"}\n')
            r,offset,pending=consume_new(p,offset,pending)
            self.assertEqual(r[0]['request_id'],'b')
    def test_dry_run_no_output_or_capture(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'new-run'
            x=run(stream=Path(d)/'new.jsonl',phase='high-challenge',
                  phase_start_utc='2026-11-17T10:00:00Z',rate_rps=5,
                  duration_seconds=15,output=out,dry_run=True)
            self.assertFalse(out.exists());self.assertEqual(x['kubernetes_mutations'],0)
    def test_refuse_existing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError):run(stream=Path(d)/'stream',phase='high-challenge',
                phase_start_utc='2026-11-17T10:00:00Z',rate_rps=5,duration_seconds=15,
                output=Path(d),dry_run=True)
    def test_reject_wrong_context(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):run(stream=Path(d)/'a',phase='high-challenge',
                phase_start_utc='2026-11-17T10:00:00Z',rate_rps=5,duration_seconds=15,
                output=Path(d)/'out',context='production',dry_run=True)
