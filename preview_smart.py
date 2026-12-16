import gui
from PyQt5.QtCore import QTimer
a=gui.QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.kind.setCurrentIndex(2)
w.path.setText('D:/资料备份')
files=[('资料%d.zip'%n,n*10**9,(n*10**9+2047)//2048) for n in [72,48,89,5]]
gui.dp.scan=lambda *args:files
w.worker.args=('.',w.priority.text(),'smart',64*2**20,tuple(gui.MODES),2,False,False)
w.show_results(gui.calculate(*w.worker.args))
assert [r[0] for r in w.tabs.currentWidget().rows]==['BD128','BD100']
assert w.iso.isEnabled()
w.grab().save('smart.png')
