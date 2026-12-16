from pathlib import Path
import tempfile
from PyQt5.QtCore import QMimeData, Qt, QTimer, QPoint, QPointF
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from disc_picker import MIME
import gui

a=gui.QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
picker=w.picker
w.grab().save('drag.png')
def drop(name):
    data=QMimeData()
    data.setData(MIME,name.encode())
    dest=picker.chosen.viewport()
    enter=QDragEnterEvent(QPoint(8,8),Qt.CopyAction,data,Qt.LeftButton,Qt.NoModifier)
    a.sendEvent(dest,enter)
    assert enter.isAccepted()
    event=QDropEvent(QPointF(8,8),Qt.CopyAction,data,Qt.LeftButton,Qt.NoModifier)
    a.sendEvent(dest,event)
    assert event.isAccepted()

drop('BD128')
drop('BD100')
drop('BD128')
assert picker.spec()=='BD128x2,BD100x1'
picker.qty.setValue(4)
assert picker.spec()=='BD128x4,BD100x1'
w.grab().save('picked.png')
picker.add('BD100',0)
assert picker.spec()=='BD100x1,BD128x4'
picker.remove.click()
assert picker.spec()=='BD128x4'
picker.reset.click()
assert not picker.spec()
drop('CD')
drop('DVD±R')
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    (root/'sample').write_bytes(b'data')
    w.path.setText(temp)
    w.start()
    w.worker.finished.connect(a.quit)
    QTimer.singleShot(3000,a.quit)
    a.exec_()
    assert w.tabs.currentWidget().rows[0][0]=='CD'
    assert w.iso.isEnabled()
    w.edit_discs()
    assert w.pages.currentWidget()==picker
    assert picker.spec()=='CDx1,DVD±Rx1'
    picker.reset.click()
    assert not w.iso.isEnabled()
print('picker OK')
