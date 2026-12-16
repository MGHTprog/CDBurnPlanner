"""Absolute sector layout of a single data image."""
from PyQt5.QtCore import Qt, QRect, QMimeData
from PyQt5.QtGui import QColor, QPainter, QDrag
from PyQt5.QtWidgets import (QWidget,QDialog,QVBoxLayout,QHBoxLayout,QLabel,
    QPushButton,QLineEdit,QTreeWidget,QTreeWidgetItem,QStyle,QComboBox,QHeaderView,QMessageBox,
    QAbstractItemView,QDialogButtonBox,QSplitter)
import disc_planner as dp
from udf_writer import START, UNIT, align, sectors

MIME='application/x-disc-file-index'


def boundaries(media,limit):
    count={'DVD-9':2,'DVD+R-DL':2,'DVD-R-DL':2,'BD50':2,'BD100':3,'BD128':4}.get(
        media.upper(),4 if 62000000<=limit<=63000000 else 1)
    return [limit*i//count for i in range(1,count)]


def arrange(starts,sizes,first,stop,breaks=(),guard=0,move=None,locked=()):
    """Compact in current order, or pin one file and push conflicts forward."""
    new=list(starts)
    cursor=first
    if (breaks or locked) and not move:
        # Fill remaining room on earlier layers with smaller files.
        spaces=[]
        for point in breaks:
            if point-guard>cursor:
                spaces.append([cursor,min(stop,point-guard)])
            cursor=max(cursor,point+guard)
        spaces.append([cursor,stop])
        for i in locked:
            if sizes[i] and starts[i]:
                a,b=starts[i],starts[i]+sizes[i]
                spaces=[(l,r) for x,y in spaces for l,r in ((x,min(y,a)),(max(x,b),y)) if l<r]
        order=sorted((i for i in range(len(sizes)) if i not in locked),key=starts.__getitem__)
        for sequence in (order,sorted(order,key=sizes.__getitem__,reverse=True)):
            heads=[x for x,_ in spaces]
            for i in sequence:
                if not sizes[i]:
                    continue
                for j,(_,end) in enumerate(spaces):
                    if heads[j]+sizes[i]<=end:
                        new[i]=heads[j]
                        heads[j]+=sizes[i]
                        break
                else:
                    break
            else:
                return new
        raise ValueError('未找到可用布局。请检查单个文件能否放入一层，或减小保护区。')
    chosen=set()
    if move:
        indices,pos=move
        chosen={indices} if isinstance(indices,int) else set(indices)
        chosen={i for i in chosen if i not in locked and sizes[i]}
        if not chosen:
            raise ValueError('请选择可移动的非空文件')
        finish=pos+sum(sizes[i] for i in chosen)
        if not first<=pos or finish>stop:
            raise ValueError(f'所选文件可用起始 LBA 为 {first} ～ {stop-(finish-pos)}')
        start=pos
        for i in sorted(chosen,key=starts.__getitem__):
            new[i]=start
            start+=sizes[i]
    for i in sorted(range(len(sizes)),key=starts.__getitem__):
        n=sizes[i]
        if not n or i in chosen or (i in locked and not starts[i]):
            continue
        if i in locked:
            if (starts[i]<finish and starts[i]+n>pos) or (cursor>starts[i] and starts[i]>=first):
                raise ValueError('目标范围与锁定文件冲突')
            cursor=max(cursor,starts[i]+n)
            continue
        x=max(cursor,starts[i]) if move else cursor
        if move and x<finish and x+n>pos:
            x=finish
        if x+n>stop:
            raise ValueError('剩余空间不足，布局未变。可先紧排、调整文件顺序或减小保护区。')
        new[i]=x
        cursor=x+n
    return new


def drag(source,index):
    mime=QMimeData()
    mime.setData(MIME,str(index).encode())
    d=QDrag(source)
    d.setMimeData(mime)
    d.exec_(Qt.CopyAction)


class FileTree(QTreeWidget):
    def __init__(self,editor,dirs):
        super().__init__()
        self.editor=editor
        self.setHeaderLabels(['目录 / 文件','原 LBA','起始 LBA','结束 LBA','扇区数'])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0,QHeaderView.Stretch)
        for col in range(1,5):
            self.setColumnWidth(col,94)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setDragEnabled(True)
        self.setIndentation(15)
        self.setAlternatingRowColors(True)
        self.setStyleSheet('QTreeWidget {background:white;alternate-background-color:#f4f7fc;border:1px solid #dbe4ed;} QTreeWidget::item:selected {background:#cfe4ff;color:#0d437c;} QTreeWidget::item {height:25px;}')
        self.rows=[]
        self.folders={'':self.invisibleRootItem()}
        folder_icon=self.style().standardIcon(QStyle.SP_DirIcon)
        file_icon=self.style().standardIcon(QStyle.SP_FileIcon)
        def folder(path):
            if path not in self.folders:
                parent,_,base=path.rpartition('/')
                item=QTreeWidgetItem(folder(parent),[base])
                item.setIcon(0,folder_icon)
                item.setToolTip(0,path)
                self.folders[path]=item
            return self.folders[path]
        for name in sorted(dirs):
            folder(name)
        for i,name in enumerate(editor.names):
            path,_,base=name.rpartition('/')
            orig=editor.original.get(name.casefold(),'—')
            item=QTreeWidgetItem(folder(path),[base,str(orig),'','',str(editor.sizes[i])])
            item.setData(0,Qt.UserRole,i)
            item.setToolTip(0,name+('（不可移动）' if i in editor.locked else ''))
            item.setIcon(0,file_icon)
            self.rows.append(item)
        self.expandToDepth(0)

    def indices(self):
        ids=set()
        stack=self.selectedItems()
        while stack:
            item=stack.pop()
            i=item.data(0,Qt.UserRole)
            if i is None:
                stack.extend(item.child(k) for k in range(item.childCount()))
            elif self.editor.sizes[i] and i not in self.editor.locked:
                ids.add(i)
        return ids

    def selectRow(self,i):
        if 0<=i<len(self.rows):
            self.clearSelection()
            self.setCurrentItem(self.rows[i])
            self.rows[i].setSelected(True)
            self.scrollToItem(self.rows[i])

    def startDrag(self,actions):
        if self.editor.selected:
            drag(self,min(self.editor.selected))


class Layers(QWidget):
    def __init__(self,editor):
        super().__init__()
        self.e=editor
        self.setMinimumSize(370,320)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.marker=None
        self.pressed=None

    def strips(self):
        bounds=[0]+self.e.points+[self.e.limit]
        w=self.width()//(len(bounds)-1)
        for i,(a,b) in enumerate(zip(bounds,bounds[1:])):
            yield QRect(i*w+6,48,w-12,self.height()-78),a,b

    def at(self,p):
        for r,a,b in self.strips():
            if r.contains(p):
                return max(a,self.e.first,a+(p.y()-r.top())*(b-a)//r.height())

    def paintEvent(self,event):
        e=self.e
        painter=QPainter(self)
        self.hits=[]
        selection=e.selected
        for j,(r,a,b) in enumerate(self.strips()):
            def paint(x,y,color):
                if x>=b or y<=a or x>=y:
                    return
                top=r.top()+(max(x,a)-a)*r.height()//(b-a)
                end=r.top()+(min(y,b)-a)*r.height()//(b-a)
                rect=QRect(r.left(),top,r.width(),max(1,end-top))
                painter.fillRect(rect,QColor(color))
                return rect
            painter.setPen(QColor('#294761'))
            painter.drawText(QRect(r.x(),0,r.width(),24),Qt.AlignCenter,f'第 {j+1} 层')
            painter.drawText(QRect(r.x(),23,r.width(),22),Qt.AlignCenter,str(a))
            painter.drawText(QRect(r.x(),r.bottom()+3,r.width(),22),Qt.AlignCenter,str(b-1))
            paint(a,b,'#e6edf5')
            paint(0,e.first,'#687890')
            paint(e.end,e.blocks,'#687890')
            for i in e.order:
                x=e.starts[i]
                color='#dc5147' if i in e.risk else ('#198985' if i%2 else '#477cc1')
                box=paint(x,x+e.sizes[i],color)
                if box:
                    self.hits.append((box,i))
                    if box.height()>22:
                        painter.setPen(Qt.white)
                        name=e.names[i].split('/')[-1]
                        painter.drawText(box,Qt.AlignCenter,painter.fontMetrics().elidedText(name,Qt.ElideMiddle,r.width()-6))
            for point in e.points:
                paint(point-max(1,e.guard),point+max(1,e.guard),'#aaffac27')
            for selected in selection:
                x=e.starts[selected]
                if x<b and x+e.sizes[selected]>a and e.sizes[selected]:
                    y=r.y()+(max(a,x)-a)*r.height()//(b-a)
                    h=max(3,(min(b,x+e.sizes[selected])-max(a,x))*r.height()//(b-a))
                    painter.setPen(QColor('#102848'))
                    painter.drawRect(r.x(),y,r.width()-1,h-1)
            if self.marker is not None:
                paint(self.marker,self.marker+max(1,e.selected_size),'#bc953cce')
        painter.end()

    def mousePressEvent(self,event):
        self.pressed=None
        for box,i in reversed(getattr(self,'hits',[])):
            if box.contains(event.pos()):
                if i not in self.e.selected:
                    self.e.table.selectRow(i)
                if not self.e.selected:
                    return
                self.pressed=event.pos()
                break

    def mouseMoveEvent(self,event):
        if self.pressed is not None and event.buttons()&Qt.LeftButton:
            if (event.pos()-self.pressed).manhattanLength()>5:
                self.pressed=None
                drag(self,min(self.e.selected))
        else:
            self.setToolTip(next((self.e.names[i] for box,i in reversed(getattr(self,'hits',[]))
                                  if box.contains(event.pos())),''))

    def dragEnterEvent(self,event):
        if event.source() in (self,self.e.table) and event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self,event):
        self.marker=self.at(event.pos())
        if self.marker is not None:
            self.e.message.setText(f'松开后将起点移至 LBA {self.marker:,}，冲突文件向后顺移')
            event.acceptProposedAction()
        self.update()

    def dragLeaveEvent(self,event):
        self.marker=None
        self.update()
        self.e.summary()

    def dropEvent(self,event):
        pos=self.at(event.pos())
        self.marker=None
        self.update()
        if pos is not None:
            event.acceptProposedAction()
            self.e.change((self.e.selected,pos))


class Editor(QDialog):
    def __init__(self,parent,image,media,previous=None,original=None):
        super().__init__(parent)
        self.setWindowTitle('文件 LBA 布局  ·  '+image.label+'  /  '+media)
        self.resize(1180,700)
        self.signature=image.signature
        self.limit,entries=image.signature
        self.names=[name for name,size in entries]
        self.sizes=[sectors(size) for name,size in entries]
        self.first,self.stop=image.first,image.stop
        self.direct=image if hasattr(image,'refs') else None
        self.locked=getattr(image,'locked',set())
        self.selected=set()
        self.selected_size=0
        self.tail=0 if self.direct else image.blocks-(START+image.mirror)
        self.starts=list(image.starts) if self.direct else [START+n.start for n in image.files]
        self.points=boundaries(media,self.limit)
        self.guard=0
        self.history=[]
        self.original=original or {}
        if self.direct:
            self.original={name.casefold():start if start else "—" for name,start in zip(self.names,self.starts)}
        elif previous and previous[0]==self.signature:
            _,self.starts,self.points,self.guard=previous
        elif self.original:
            suggested=[self.original.get(name.casefold()) for name in self.names]
            cursor=self.first
            for i in sorted(range(len(entries)),key=lambda i:suggested[i] if suggested[i] is not None else self.limit):
                if self.sizes[i]:
                    self.starts[i]=max(cursor,suggested[i] or 0)
                    cursor=self.starts[i]+self.sizes[i]
            if cursor>self.stop:
                self.starts=[START+n.start for n in image.files]
        form=QVBoxLayout(self)
        form.addWidget(QLabel('从左到右排列各层，每层从上到下 LBA 递增。拖动文件行或色块，落点为文件起点。蓝绿为文件，红色为风险，灰色为保留区，浅色为空闲。'))
        tools=QHBoxLayout()
        form.addLayout(tools)
        if self.direct:
            tools.addWidget(QLabel(image.kind+'  ·  目标盘型'))
            self.medium=QComboBox()
            self.medium.addItems(['原大小']+list(dp.PRESETS))
            self.medium.setCurrentText(media)
            self.medium.currentTextChanged.connect(self.set_medium)
            tools.addWidget(self.medium)
            if image.reason:
                form.addWidget(QLabel(image.reason))
        tools.addWidget(QLabel('Ctrl / Shift 多选，选目录包含子目录。批量移动按当前 LBA 顺序连续放置。'),1)
        if original:
            form.addWidget(QLabel('原 LBA 来自镜像目录，未识别或无数据时显示 —。重建时以起始 LBA 列为准，碎片文件仅显示原首段。'))
        line=QHBoxLayout()
        form.addLayout(line)
        line.addWidget(QLabel('换层后首个 LBA（默认等分估算，按实盘校正）'))
        self.breaks=QLineEdit(', '.join(map(str,self.points)))
        self.breaks.setPlaceholderText('逗号分隔，留空为单层')
        line.addWidget(self.breaks,1)
        line.addWidget(QLabel('两侧各留扇区'))
        self.margin=QLineEdit(str(self.guard))
        self.margin.setMaximumWidth(86)
        line.addWidget(self.margin)
        def button(line,text,fn):
            b=QPushButton(text)
            b.clicked.connect(fn)
            line.addWidget(b)
        button(line,'更新分层',self.update_points)
        split=QSplitter()
        form.addWidget(split,1)
        self.table=t=FileTree(self,getattr(image,'dirs',()))
        button(tools,'全部展开',t.expandAll)
        button(tools,'全部收起',t.collapseAll)
        button(tools,'全选',t.selectAll)
        self.canvas=Layers(self)
        split.addWidget(t)
        split.addWidget(self.canvas)
        split.setSizes([650,475])
        line=QHBoxLayout()
        form.addLayout(line)
        line.addWidget(QLabel('起始 LBA'))
        self.pos=QLineEdit()
        line.addWidget(self.pos)
        button(line,'移动',self.manual)
        button(line,'撤销',self.undo)
        button(line,'按当前位置紧排',lambda:self.change())
        button(line,'自动避开换层点',lambda:self.change(avoid=True))
        self.message=QLabel()
        self.message.setTextFormat(Qt.PlainText)
        form.addWidget(self.message)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('另存 ISO…' if self.direct else '应用到本盘')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addWidget(buttons)
        t.itemSelectionChanged.connect(self.select)
        self.refresh()
        t.selectRow(next((i for i,n in enumerate(self.sizes) if n and i not in self.locked),0))
        self.pos.returnPressed.connect(self.manual)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

    def select(self):
        self.selected=self.table.indices()
        self.selected_size=sum(self.sizes[i] for i in self.selected)
        self.pos.setText(str(min(self.starts[i] for i in self.selected)) if self.selected else '')
        self.canvas.update()
        self.summary()

    def set_medium(self,media):
        self.direct.set_media(media)
        self.limit=self.direct.limit
        self.stop=self.direct.stop
        self.points=boundaries(media,self.limit)
        self.breaks.setText(', '.join(map(str,self.points)))
        self.refresh()

    def update_points(self):
        try:
            s=self.breaks.text().strip().replace('，',',')
            points=[int(x) for x in s.split(',')] if s else []
            guard=int(self.margin.text())
            if (len(points)>3 or points!=sorted(set(points)) or
                any(not 0<x<self.limit for x in points) or not 0<=guard<self.limit):
                raise ValueError
        except ValueError:
            self.message.setText('请输入盘内递增的 1～3 个换层 LBA 或留空，保护扇区为非负整数。')
            return False
        if (self.points,self.guard)!=(points,guard):
            self.points,self.guard=points,guard
            self.refresh()
        return True

    def manual(self):
        if self.selected and self.pos.text().strip().isdecimal() and len(self.pos.text())<=12:
            self.change((self.selected,int(self.pos.text())))
        else:
            self.message.setText('请选择非空文件，输入十进制起始 LBA。')

    def change(self,move=None,avoid=False):
        if not self.update_points():
            return
        if self.direct and self.direct.reason:
            self.message.setText(self.direct.reason)
            return
        try:
            new=arrange(self.starts,self.sizes,self.first,self.stop,self.points if avoid else (),self.guard,move,self.locked)
            if self.direct:
                self.direct.validate(new)
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.history=(self.history+[self.starts])[-30:]
        self.starts=new
        self.refresh()

    def undo(self):
        if self.history:
            self.starts=self.history.pop()
            self.refresh()

    def refresh(self):
        self.order=sorted((i for i,n in enumerate(self.sizes) if n and self.starts[i]),key=self.starts.__getitem__)
        self.risk=set()
        self.end=self.first
        for i,x in enumerate(self.starts):
            y=x+self.sizes[i]
            if self.sizes[i] and x:
                self.end=max(self.end,y)
                if any(x<p+self.guard and y>p-self.guard for p in self.points):
                    self.risk.add(i)
            for col,value in [(2,x),(3,y-1)]:
                self.table.rows[i].setText(col,str(value) if self.sizes[i] and x else '—')
            for col in range(5):
                self.table.rows[i].setForeground(col,QColor('#9099a5' if i in self.locked else '#c4332b' if i in self.risk else '#203850'))
        self.blocks=self.direct.output_blocks(self.starts) if self.direct else align(self.end,UNIT)+self.tail
        self.select()
        self.summary()

    def summary(self):
        gap=self.end-self.first-sum(self.sizes)
        extra=f'改动 {sum(a!=b for a,b in zip(self.starts,self.direct.starts))} 个' if self.direct else f'补零 {gap/512:,.2f} MiB'
        self.message.setText(f'选中 {len(self.selected)} 个可移动文件（{self.selected_size/512:,.2f} MiB）  ·  LBA {self.first} ～ {self.stop-1:,}  ·  风险 {len(self.risk)} 个  ·  {extra}  ·  镜像 {self.blocks/512:,.2f} MiB')

    def confirm_layout(self):
        if not self.update_points():
            return
        if self.risk and (not self.direct or self.starts!=self.direct.starts) and QMessageBox.question(self,'仍有风险',f'有 {len(self.risk)} 个文件跨层或进入保护区。仍要应用吗？',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        return True

    def accept(self):
        if not self.confirm_layout():
            return
        self.layout_data=(self.signature,self.starts,self.points,self.guard)
        super().accept()
