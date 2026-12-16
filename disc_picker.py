"""Drag presets into an ordered, quantity-limited stock list."""
from PyQt5.QtCore import Qt, QMimeData, QSize, pyqtSignal
from PyQt5.QtGui import QDrag, QIcon
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QAbstractItemView, QLabel, QPushButton, QSpinBox)
import disc_planner as dp

TYPES = ('BD128','BD100','BD50','BD25','DVD±R','DVD-RAM','DVD-9','DVD+R-DL','CD')
MIME = 'application/x-cdburnplanner-disc'


class DiscList(QListWidget):
    dropped = pyqtSignal(str,int)

    def __init__(self,selected=False):
        super().__init__()
        self.selected = selected
        self.setDragEnabled(True)
        self.setAcceptDrops(selected)
        self.setDragDropMode(QAbstractItemView.DragDrop if selected else QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setIconSize(QSize(24,24))
        self.setSpacing(2)
        self.setStyleSheet('''
        QListWidget {background:#f6f9fe;border:1px solid #d6e2f1;border-radius:9px;padding:4px;}
        QListWidget::item {color:#244164;border:1px solid #e1e9f4;border-radius:6px;background:white;padding-left:6px;}
        QListWidget::item:hover {border-color:#8eaff8;}
        QListWidget::item:selected {background:#e0ecff;border-color:#598fea;color:#154fbf;}
        ''')

    def startDrag(self, actions):
        item = self.currentItem()
        if not item:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME,item.data(Qt.UserRole).encode())
        drag.setMimeData(mime)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        drag.exec_(Qt.CopyAction)

    def dragEnterEvent(self,e):
        if self.selected and e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self,e):
        self.dragEnterEvent(e)
        if e.isAccepted():
            self.setCurrentRow(self.indexAt(e.pos()).row())

    def dropEvent(self,e):
        if not self.selected or not e.mimeData().hasFormat(MIME):
            e.ignore()
            return
        name = bytes(e.mimeData().data(MIME)).decode(errors='replace')
        if name not in TYPES:
            e.ignore()
            return
        pos = self.indexAt(e.pos()).row() if e.source() is self else -1
        if e.source() is self and pos<0:
            pos = self.count()-1
        self.dropped.emit(name,pos)
        e.acceptProposedAction()


class Picker(QWidget):
    changed = pyqtSignal()
    def __init__(self,icon):
        super().__init__()
        self.icon = QIcon(icon)
        self.catalog = DiscList()
        self.chosen = DiscList(True)
        self.counts = {}
        self.dm = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0,4,0,0)
        layout.addWidget(QLabel('将左侧光盘拖到右侧，或双击添加。重复添加可增加张数。'))
        lists = QHBoxLayout()
        for title,box in [('可选盘型',self.catalog),('已选光盘 · 拖动排序',self.chosen)]:
            col = QVBoxLayout()
            col.addWidget(QLabel('<b>'+title+'</b>'))
            col.addWidget(box)
            lists.addLayout(col,1)
        layout.addLayout(lists,1)
        self.placeholder = QLabel('拖到这里添加光盘',self.chosen.viewport())
        self.placeholder.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.placeholder.setStyleSheet('color:#617894;padding:12px')
        self.placeholder.adjustSize()
        tools = QHBoxLayout()
        tools.addWidget(QLabel('选中盘型的张数'))
        self.qty = QSpinBox()
        self.qty.setRange(1,999999)
        self.qty.setFixedWidth(98)
        tools.addWidget(self.qty)
        tools.addStretch()
        self.remove = QPushButton('移除')
        self.reset = QPushButton('清空')
        tools.addWidget(self.remove)
        tools.addWidget(self.reset)
        layout.addLayout(tools)
        self.total = QLabel()
        layout.addWidget(self.total)
        self.catalog.itemDoubleClicked.connect(lambda item:self.add(item.data(Qt.UserRole)))
        self.chosen.dropped.connect(self.add)
        self.chosen.currentRowChanged.connect(self.select)
        self.qty.valueChanged.connect(self.update_count)
        self.remove.clicked.connect(self.delete)
        self.reset.clicked.connect(self.clear_all)
        self.refresh_catalog(False)
        self.refresh()

    def item(self,box,name,text):
        item = QListWidgetItem(self.icon,text,box)
        item.setData(Qt.UserRole,name)
        item.setSizeHint(QSize(180,34))

    def refresh_catalog(self,dm):
        self.dm = dm
        self.catalog.clear()
        for name in TYPES:
            n = dp.capacity(name,dm)
            size = f'{n/2**30:.2f} GiB' if n>=2**30 else f'{n/2**20:.2f} MiB'
            self.item(self.catalog,name,f' {name}    {size}')
        self.summary()

    def add(self,name,pos=-1):
        if pos<0:
            self.counts[name] = min(999999,self.counts.get(name,0)+1)
        elif name in self.counts:
            pair = (name,self.counts.pop(name))
            pairs = list(self.counts.items())
            pairs.insert(pos,pair)
            self.counts = dict(pairs)
        self.refresh(name)

    def select(self,row):
        item = self.chosen.item(row)
        self.qty.setEnabled(bool(item))
        self.remove.setEnabled(bool(item))
        self.qty.blockSignals(True)
        self.qty.setValue(self.counts.get(item.data(Qt.UserRole),1) if item else 1)
        self.qty.blockSignals(False)

    def update_count(self,value):
        item = self.chosen.currentItem()
        if item:
            name = item.data(Qt.UserRole)
            self.counts[name] = value
            item.setText(f' {name}    × {value}')
            self.summary()
            self.changed.emit()

    def delete(self):
        item = self.chosen.currentItem()
        if item:
            self.counts.pop(item.data(Qt.UserRole))
            self.refresh()

    def clear_all(self):
        self.counts.clear()
        self.refresh()

    def refresh(self,current=None):
        self.chosen.clear()
        for name,count in self.counts.items():
            self.item(self.chosen,name,f' {name}    × {count}')
        self.chosen.setCurrentRow(list(self.counts).index(current) if current else 0)
        self.select(self.chosen.currentRow())
        self.placeholder.setVisible(not self.counts)
        self.reset.setEnabled(bool(self.counts))
        self.summary()
        self.changed.emit()

    def summary(self):
        total = sum(dp.capacity(k,self.dm)*n for k,n in self.counts.items())
        self.total.setText(f'库存 {sum(self.counts.values())} 张    ·    合计 {total/2**30:.2f} GiB（未扣文件系统预留）')

    def spec(self):
        return ','.join(f'{k}x{n}' for k,n in self.counts.items())

