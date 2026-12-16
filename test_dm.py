import gui, iso_gui, tempfile
from pathlib import Path
from PyQt5.QtCore import QTimer
dp=gui.dp
expected={'BD25':11826176,'BD50':23652352,'BD100':47305728,'BD128':60403712}
reserve=64*2**20
for key,n in expected.items():
    assert dp.capacity(key,True)==2048*n
    for row in [dp.inventory(key+'x2',reserve,'count',True)[0],
                dp.smart_stock(key[2:],reserve,True)[0]]:
        assert row[1]==n-32768
    print(key, n,gui.amount(n*2048),gui.amount(n*2048-reserve))
for name in ['DVD±R','CD','DVD-RAM','11826176s','128GB']:
    assert dp.capacity(name)==dp.capacity(name,True)
a=gui.QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.kind.setCurrentIndex(0)
w.dm.setChecked(True)
w.grab().save('bd.png')
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    (root/'sample').write_bytes(b'123')
    w.path.setText(folder)
    for i in range(3):
        w.kind.setCurrentIndex(i)
        w.priority.setText('128,100')
        w.stock.setText('BD128x1,DVDx1')
        w.start()
        w.worker.finished.connect(a.quit)
        QTimer.singleShot(5000,a.quit)
        a.exec_()
        rows=w.tabs.currentWidget().rows
        key=rows[0][0]
        assert rows[0][2]==dp.capacity(key,True)-dp.base_reserve(dp.capacity(key,True),None)-4096
        jobs=iso_gui.jobs_for(root,w.files,rows,['sample'],'TEST',-1,root)
        assert jobs[0][2]==dp.capacity(key,True)//2048
        w.dm.setChecked(False)
        assert w.tabs.count()==0
        w.dm.setChecked(True)
    dp.scan=lambda *args:[('a',124000000000,60546875)]
    for goal,stock in [('smart','128,100'),('count','BD128x1,DVDx1')]:
        args=(folder,stock,goal,reserve,('ordered',),1,False,False)
        assert gui.calculate(*args,False)[2][0][2][0][0]=='BD128'
        try: gui.calculate(*args,True)
        except ValueError: pass
        else: raise AssertionError
print('DM OK')

