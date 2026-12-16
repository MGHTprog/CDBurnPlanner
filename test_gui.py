import gui, tempfile, io, csv
from pathlib import Path
from PyQt5.QtCore import QTimer
a=gui.QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.kind.setCurrentIndex(0)
w.grab().save('initial.png')
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    for i,n in enumerate([6,6,4,4,0]):
        (root/f'资料{i}.dat').write_bytes(bytes(2048*n))
    w.path.setText(tmp)
    w.cap.setCurrentText('10s')
    w.count.setValue(2)
    w.reserve.setText('0')
    w.start()
    w.worker.finished.connect(a.quit)
    QTimer.singleShot(5000,a.quit)
    a.exec_()
    assert w.tabs.count()==2
    w.grab().save('result.png')
    assert [len(w.tabs.widget(i).rows) for i in range(2)]==[3,2]
    for i in range(2):
        out=io.StringIO()
        gui.write_csv(out,w.files,w.tabs.widget(i).rows)
        assert len(list(csv.reader(io.StringIO(out.getvalue()))))==6
    args=(0,tuple(gui.MODES),2,False,False)
    results=gui.calculate(tmp,'10sx2@4,20sx1@10','cost',*args)[2]
    print(results)
    assert '总价 8' in results[1][1]
    assert not gui.calculate(tmp,'10sx1','count',*args)[2][0][2]
    try: gui.calculate(tmp,'5sx10','count',*args)
    except ValueError as e: assert '单个文件' in str(e)
    else: raise AssertionError()
    print('OK')
