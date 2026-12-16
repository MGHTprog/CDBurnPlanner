"""Regression tests for Windows TEMP and destination permission failures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from time import monotonic
from iso_gui import Writer, jobs_for, output_stream
from iso_positions import original_lbas


def run():
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        output=root/'output'
        output.mkdir()
        files=[('driver.run',3,1),('archive.tar.gz',4,1)]
        rows=[('BD25',2048,0,[i],12219392*2048) for i in range(2)]
        for name,n,_ in files:
            (root/name).write_bytes(bytes(range(n)))
        worker=Writer()
        worker.jobs=jobs_for(root,files,rows,[x[0] for x in files],'DISC',-1,output)
        mkdir=Path.mkdir
        opened=Path.open
        attempts=[]
        def deny_dirs(p,*args,**kwargs):
            if p.parent==output:
                attempts.append(p)
                raise PermissionError('no subfolders')
            return mkdir(p,*args,**kwargs)
        def deny_files(p,*args,**kwargs):
            if p.parent==output:
                attempts.append(p)
                raise PermissionError('output denied')
            return opened(p,*args,**kwargs)
        with patch('tempfile.mkdtemp',side_effect=AssertionError('unsafe retry loop')),patch.object(Path,'mkdir',deny_dirs):
            with patch.object(Path,'open',deny_files):
                start=monotonic()
                worker.run()
                elapsed=monotonic()-start
                assert 'output denied' in worker.error and str(output) in worker.error,worker.error
                assert len(attempts)==1 and not list(output.iterdir())
                print('Denied output, one attempt, seconds',round(elapsed,3))
            attempts.clear()
            worker.run()
            assert not worker.error and len(worker.completed)==2,worker.error
            assert not attempts
            for target,(name,_,_) in zip(worker.completed,files):
                assert 'data/'+name in original_lbas(target)
            with patch.object(Path,'mkdir',side_effect=PermissionError('TEMP denied')) as failed:
                worker.run()
                assert failed.call_count==1 and 'TEMP denied' in worker.error
        target=output/'DISC_01.iso'
        before=target.read_bytes()
        for exception in (InterruptedError,FileExistsError):
            try:
                with output_stream(target) as stream:
                    stream.write(b'partial')
                    if exception is InterruptedError:
                        raise InterruptedError
            except exception:
                pass
            else:
                raise AssertionError('expected failure')
            assert target.read_bytes()==before and not list(output.glob('*.part'))
        print('No mkdir under output, two ISO readbacks, TEMP failure, cancellation, existing file OK')


if __name__=='__main__':
    run()
