import gui, iso_gui, tempfile
from pathlib import Path
from PyQt5.QtCore import QTimer
dp=gui.dp
mib=2**20
a=gui.QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.kind.setCurrentIndex(0)
for kind,margin in [('CD',2),('DVD±R',4),('DVD-RAM',4),('DVD-9',8),('BD128',64)]:
    assert dp.base_reserve(dp.capacity(kind),None)==margin*mib
    assert dp.base_reserve(dp.capacity(kind),123)==123
for stock in [dp.smart_stock('CD,DVD,128',None),dp.inventory('CDx2,DVDx2,BD128x1',None,'count')]:
    assert sorted([(r[0]-r[1]*2048)//mib for r in stock])==[2,4,64]
assert sum(dp.planning_weights([('foo/'+str(i),0,0) for i in range(2000)],None))>2000
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    src=root/'src'
    src.mkdir()
    w.path.setText(str(src))
    for kind in ['CD','DVD±R']:
        raw=dp.capacity(kind)
        size=raw-dp.base_reserve(raw,None)-4096
        with (src/'data.bin').open('wb') as f:
            f.truncate(size)
        w.cap.setCurrentText(kind)
        w.start()
        w.worker.finished.connect(a.quit)
        timer=QTimer(); timer.timeout.connect(a.quit); timer.start(15000)
        a.exec_(); timer.stop()
        rows=w.tabs.currentWidget().rows
        assert len(rows)==1 and rows[0][1]==rows[0][2]==size
        if kind=='CD':
            w.grab().save('cd.png')
        writer=iso_gui.Writer()
        writer.jobs=iso_gui.jobs_for(src,w.files,rows,['data.bin'],'TEST',-1,root)
        assert writer.jobs[0][2]==raw//2048
        writer.done.connect(print)
        writer.start()
        writer.wait()
        a.processEvents()
        image=writer.completed[0]
        actual=image.stat().st_size
        print(kind,size,actual,raw,(raw-actual)/mib)
        assert size<actual<=raw
        image.unlink()
print('reserve OK')


