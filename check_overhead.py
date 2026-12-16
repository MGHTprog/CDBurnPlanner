import tempfile,subprocess
from pathlib import Path
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    p=root/'sample'
    p.write_bytes(b'x'*2048)
    for n,per in [(1,1),(100,100),(1000,1000),(1000,10),(2000,100)]:
        f=root/f'{n}-{per}.iso'
        jobs=''.join(f'{p}\t目录{i//per}/测试{i}.bin\n' for i in range(n))
        subprocess.run(['IsoWriter.exe',str(f),'TEST','359849'],input=jobs.encode(),check=True)
        print(n,per,(f.stat().st_size-2048*n)/1048576)
