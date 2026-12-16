from pathlib import Path
import tempfile,subprocess,hashlib,zlib,json,csv
import gui,iso_gui
from disc_index import parse_date

def run():
    with tempfile.TemporaryDirectory() as tmp:
        out=Path(tmp)
        src=out/'src'
        src.mkdir()
        files=[('笔记.txt',3,1),('1.ZIP',5,1),('空',0,0)]
        paths=['子目录/笔记 #%.txt','归档/1.ZIP','空']
        rows=[('CD',2048,0,[0],736970752),('DVD',2048,0,[1,2],4700372992)]
        for name,n,_ in files:
            (src/name).write_bytes(bytes(range(n)))
        jobs=iso_gui.jobs_for(src,files,rows,paths,'归档',-1,out,'20261216','20270101','备注正文',True,Path('disc.ico'))
        worker=iso_gui.Writer()
        worker.jobs=jobs
        worker.run()
        assert len(worker.completed)==2
        for i,target in enumerate(worker.completed):
            root=out/str(i)
            subprocess.run([r'C:\Program Files\7-Zip-Zstandard\7z.exe','x',str(target),'-o'+str(root)],check=True,stdout=subprocess.PIPE)
            idx=root/'_INDEX'
            assert (root/'disc.ico').read_bytes()==Path('disc.ico').read_bytes()
            assert (root/'autorun.inf').read_text()=='[autorun]\nicon=disc.ico\n'
            assert (idx/'readme.txt').read_text(encoding='utf8')=='备注正文'
            assert (idx/'BurnDate20261216.txt').exists() and (idx/'ReBurnDate20270101.txt').exists()
            assert json.loads((idx/'disc_info.json').read_text(encoding='utf8'))['disc']==i+1
            page=(idx/'index.html').read_text(encoding='utf8')
            assert '归档/1.ZIP' in page and '笔记 #%.txt' in page
            Path(f'build/index{i}.html').write_text(page,encoding='utf8')
            listing=list(csv.reader((idx/'files.csv').read_text(encoding='utf-8-sig').splitlines()))
            assert len(listing)==len(rows[i][3])+1
            for x in rows[i][3]:
                name='data/'+paths[x]
                data=(root/name).read_bytes()
                assert data==(src/files[x][0]).read_bytes()
                assert f'{name} {zlib.crc32(data):08X}' in (idx/'check.txt').read_text(encoding='utf8')
                assert f'{hashlib.sha256(data).hexdigest()}  {name}' in (idx/'SHA256SUMS.txt').read_text(encoding='utf8')
        jobs=iso_gui.jobs_for(src,files,rows,paths,'重制',1,out)
        assert jobs[0][1]=='重制_02' and len(jobs[0][-1]['items'])==3
        try:parse_date('20260229')
        except ValueError:pass
        else:raise AssertionError
        print('catalog and checksum checks passed')
if __name__=='__main__':run()
