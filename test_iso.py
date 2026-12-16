from pathlib import Path
import tempfile, subprocess, gui, iso_gui as iso
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication
a=QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.kind.setCurrentIndex(0)
assert gui.dp.capacity('DVD-R')==gui.dp.capacity('DVD+R')
with tempfile.TemporaryDirectory() as tmp:
    out=Path(tmp)
    src=out/'输入'
    src.mkdir()
    for n in ['目录/文件.txt','空文件','文件二.dat']:
        p=src/n
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(bytes(range(256))*4800 if n!='空文件' else b'')
    w.path.setText(str(src))
    w.cap.setCurrentText('3MiB')
    w.reserve.setText('1MiB')
    w.worker.args=(str(src),(3145728,1024,4,None,'3MiB'),'count',1048576,tuple(gui.MODES),2,False,False)
    w.show_results(gui.calculate(*w.worker.args))
    rows=w.tabs.widget(0).rows
    dlg=iso.IsoDialog(w,rows)
    idx=dlg.model.index(0,2)
    dlg.model.setData(idx,'归档/新文件.dat',Qt.EditRole)
    dlg.grab().save('iso.png')
    w.grab().save('result.png')
    assert len(rows)==2
    worker=iso.Writer()
    worker.jobs=iso.jobs_for(src,w.files,rows,dlg.model.paths,'备份',-1,out)
    worker.done.connect(print)
    worker.start()
    worker.wait()
    a.processEvents()
    assert len(worker.completed)==2
    for k,target in enumerate(worker.completed):
        assert target.stat().st_size<=3145728
        assert target.stem.encode('utf-16be') in target.read_bytes()
        assert b'*OSTA UDF Compliant::2.50' in subprocess.check_output([r'C:\Program Files\7-Zip-Zstandard\7z.exe','l',str(target)])
        ext=out/str(k)
        subprocess.run([r'C:\Program Files\7-Zip-Zstandard\7z.exe','x',str(target),'-o'+str(ext)],check=True,stdout=subprocess.PIPE)
        for x in rows[k][3]:
            assert (src/w.files[x][0]).read_bytes()==(ext/'data'/dlg.model.paths[x]).read_bytes()
    print('ISO round trip OK')

