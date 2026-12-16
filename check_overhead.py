import tempfile
from udf_writer import Image
from pathlib import Path
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    p=root/'sample'
    p.write_bytes(b'x'*2048)
    for n,per in [(1,1),(100,100),(1000,1000),(1000,10),(2000,100)]:
        f=root/f'{n}-{per}.iso'
        jobs=[(p,f'目录{i//per}/测试{i}.bin',2048) for i in range(n)]
        image=Image('TEST',jobs,359849)
        with f.open('xb') as stream:
            image.write(stream)
        print(n,per,(f.stat().st_size-2048*n)/1048576)
