import json,os,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from autopilot.core import atomic_json

class AtomicStateTests(unittest.TestCase):
    def test_transient_reader_lock_keeps_old_data_then_commits(self):
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)/'state.json';atomic_json(dest,{'old':True})
            replace=os.replace;calls=[]
            def locked(source,target):
                calls.append(source)
                if len(calls)<3:
                    self.assertEqual(json.loads(dest.read_text()),{'old':True})
                    raise PermissionError('reader holds delete-sharing lock')
                return replace(source,target)
            with patch('autopilot.core.os.replace',side_effect=locked),patch('autopilot.core.time.sleep'):
                atomic_json(dest,{'new':True})
            self.assertEqual(json.loads(dest.read_text()),{'new':True})
            self.assertEqual(list(Path(folder).glob('*.tmp')),[])
    def test_persistent_failure_is_reported_and_preserves_old_file(self):
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)/'state.json';atomic_json(dest,{'old':True})
            with patch('autopilot.core.os.replace',side_effect=PermissionError('denied')),patch('autopilot.core.time.sleep'):
                with self.assertRaises(PermissionError):atomic_json(dest,{'new':True})
            self.assertEqual(json.loads(dest.read_text()),{'old':True})
            self.assertEqual(list(Path(folder).glob('*.tmp')),[])
    @unittest.skipUnless(os.name=='nt','actual Windows reader sharing semantics')
    def test_real_windows_file_handle_held_by_reader(self):
        import win32file,win32con
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)/'owner.json';atomic_json(dest,{'old':True})
            handle=win32file.CreateFile(str(dest),win32con.GENERIC_READ,win32con.FILE_SHARE_READ,
                None,win32con.OPEN_EXISTING,0,None)
            errors=[]
            def write():
                try:atomic_json(dest,{'new':True})
                except Exception as exc:errors.append(exc)
            writer=threading.Thread(target=write);writer.start();time.sleep(.2)
            self.assertTrue(writer.is_alive())
            handle.Close();writer.join(3)
            self.assertFalse(writer.is_alive());self.assertEqual(errors,[])
            self.assertEqual(json.loads(dest.read_text()),{'new':True})

if __name__=='__main__':unittest.main()
