from pathlib import Path
import tempfile, subprocess
from udf_writer import Image,BLOCK,entry,timestamp,datetime,timezone,INLINE,EXTENT

def run():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        p=root/'测试.dat'
        p.write_bytes(bytes(range(256))*13)
        files=[(p,f'资料{i%4}/文件-{i:04}说明.txt',p.stat().st_size) for i in range(1100)]
        files.append((p,'资料0/abc长文件'*5+'.txt',p.stat().st_size))
        target=root/'many.iso'
        img=Image('UDF测试',files,50000)
        with target.open('xb') as f:
            img.write(f)
        try: Image('测试',files,img.blocks-1)
        except ValueError as e: assert '超出' in str(e)
        else: raise AssertionError
        try: Image('测试',files,50000,lambda:True)
        except InterruptedError: pass
        else: raise AssertionError
        out=root/'out'
        subprocess.run([r'C:\Program Files\7-Zip-Zstandard\7z.exe','x',str(target),'-o'+str(out)],check=True,stdout=subprocess.PIPE)
        for src,name,size in files:
            assert (out/name).read_bytes()==src.read_bytes()
        b=entry(4,5,17,timestamp(datetime.now(timezone.utc)),32,INLINE*EXTENT+1)
        assert len(b)==BLOCK*2
        print('multi-directory 1101 files, size guard, cancel, continuation OK')

if __name__=='__main__':
    run()
