"""Create data ISOs with the standalone UDF 2.50 writer without modifying the source tree."""
from udf_writer import Image
from lba_editor import Editor
import disc_folders
import disc_planner as dp
from disc_index import Catalog,parse_date
from PyQt5.QtWidgets import QCheckBox,QPlainTextEdit
from contextlib import contextmanager
from uuid import uuid4
import tempfile
import shutil
from time import monotonic
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal, QAbstractTableModel, QModelIndex
from PyQt5.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QComboBox, QTreeWidget, QTreeWidgetItem, QHeaderView, QStyle, QAbstractItemView,
                             QFileDialog, QMessageBox, QProgressBar)


def checked_path(value):
    value = value.strip().replace('\\','/').lstrip('/')
    for part in value.split('/'):
        if (not part or part.endswith((' ','.')) or len(part.encode('utf-16-be')) > 250
                or any(c in '<>:"|?*' or ord(c)<32 for c in part)):
            raise ValueError('请检查镜像内路径，不能包含空目录、上级目录或非法字符。')
    return value


class Paths(QAbstractTableModel):
    def __init__(self, files, rows):
        super().__init__()
        self.files = files
        self.items = [(n,x) for n,row in enumerate(rows) for x in row[3]]
        self.paths = [f[0] for f in files]

    def rowCount(self, parent=QModelIndex()):
        return len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 3

    def headerData(self, col, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ['盘号','源文件','data 下的路径（双击修改）'][col]

    def data(self, idx, role):
        if role in (Qt.DisplayRole,Qt.EditRole,Qt.ToolTipRole):
            n,x = self.items[idx.row()]
            return (f'{n+1:02}', self.files[x][0], self.paths[x])[idx.column()]

    def flags(self, idx):
        flags = super().flags(idx)
        return flags | Qt.ItemIsEditable if idx.column()==2 else flags

    def setData(self, idx, value, role):
        if role != Qt.EditRole or idx.column()!=2:
            return False
        self.paths[self.items[idx.row()][1]] = value
        self.dataChanged.emit(idx,idx)
        return True


def jobs_for(root, files, rows, paths, label, selected, output, burn="", reburn="", note="", sha=False, icon=None, folders=None, sources=None, preview=False, report=None):
    suffix = len(rows)>1
    if not label or len(label.encode('utf-16-be')) > (24 if suffix else 30) or any(
            c in '<>:"/\\|?*' or ord(c)<32 for c in label) or label.endswith('.'):
        raise ValueError('卷名请输入 1～15 个常用字符，多盘方案最多 12 个，不能包含路径符号。')
    volumes=[label+(f'_{i+1:02}' if suffix else '') for i in range(len(rows))]
    def destination(i,path):
        if report:
            report('整理镜像路径',i+1,len(paths),path)
        return 'data/'+checked_path(path)
    paths=[destination(i,x) for i,x in enumerate(paths)]
    items=[(n,paths[x],files[x][1]) for n,row in enumerate(rows) for x in row[3]]
    extra=[]
    for i,values in enumerate(folders or [{} for _ in rows]):
        for folder in values.values():
            if not preview and output.resolve().is_relative_to(Path(folder).resolve()):
                raise ValueError('请在附加文件夹之外保存 ISO。')
        try:
            if report:
                report('扫描附加目录',i+1,len(rows),'')
            entries=disc_folders.collect(values,report)
        except (OSError,ValueError) as error:
            raise ValueError(f'第 {i+1} 张盘的附加目录无法读取：{error}') from error
        extra.append(entries)
        items.extend((i,path,size) for _,path,size in entries)
    settings=dict(volumes=volumes,items=items,burn=parse_date(burn),
                  reburn=parse_date(reburn,True),note=note,sha=sha,icon=icon)
    jobs = []
    for n,(_,_,cap,group,raw) in enumerate(rows):
        wanted = selected<0 or n==selected
        vol = volumes[n]
        if len(vol.encode('utf-16-be'))>30:
            raise ValueError('加盘号后卷名过长，请缩短卷名。')
        target = output / (vol+'.iso')
        if wanted and not preview and (target.exists() or target.is_reserved()):
            raise ValueError(f'文件名已存在或不可用，请修改卷名或更换输出目录。\n{target}')
        manifest, seen, dirs = [], set(), set()
        for seq,x in enumerate(group,1):
            name,size,_ = files[x]
            if report:
                report('检查路径冲突',seq,len(group),name)
            src = sources[x] if sources else root / name
            if wanted and not report and src.stat().st_size != size:
                raise ValueError(f'源文件大小已变化，请重新分盘。\n{name}')
            dest = paths[x]
            key = dest.casefold()
            parents = {key[:i] for i,c in enumerate(key) if c=='/'}
            if key in seen or key in dirs or parents & seen:
                raise ValueError(f'第 {n+1} 张镜像内路径冲突\n{dest}')
            seen.add(key)
            dirs.update(parents)
            manifest.append((src,dest,size))
        if wanted:
            manifest.extend(extra[n])
            if sum((size+2047)//2048 for _,_,size in manifest)>raw//2048:
                raise ValueError(f'第 {n+1} 张盘加入附加目录后超出容量，请调整目录或更换盘型。')
            jobs.append((target,vol,raw//2048,manifest,dict(settings,here=n,media=rows[n][0],capacity=raw)))
    return jobs


@contextmanager
def catalog_workspace():
    # Windows mkdtemp can retry a permission failure up to TMP_MAX times.
    # Never create catalog subdirectories under the chosen output directory.
    folder=Path(tempfile.gettempdir())/('CDBurn-index-'+uuid4().hex)
    try:
        folder.mkdir(mode=0o700)
    except OSError as exc:
        raise OSError(f'无法创建索引临时目录 {folder}\n{exc}') from exc
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


@contextmanager
def output_stream(target):
    # Keep the final rename on the same volume. Only clean up our own file.
    part=target.with_name('CDBurn-'+uuid4().hex+'.part')
    try:
        stream=part.open('xb')
    except OSError as exc:
        raise OSError(f'无法在所选目录创建镜像，请改选可写的保存目录。\n{target.parent}\n{exc}') from exc
    try:
        with stream:
            yield stream
        if target.exists():
            raise FileExistsError(f'文件已存在，未覆盖：{target}')
        part.rename(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class Writer(QThread):
    progress = pyqtSignal(str)
    percent = pyqtSignal(int)
    done = pyqtSignal(str)

    request = None

    def report(self,stage,index=0,count=0,name=''):
        if self.isInterruptionRequested():
            raise InterruptedError('已取消生成')
        self.detail=(stage,index,count,name,monotonic())

    def run(self):
        self.completed = []
        self.error=''
        try:
            if self.request:
                args,layouts=self.request
                self.jobs=jobs_for(*args,report=self.report)
                for *_,info in self.jobs:
                    info['layout']=layouts.get(info['here'])
            for dry in ([True,False] if len(self.jobs)>1 else [False]):
                for num,(target,vol,blocks,manifest,info) in enumerate(self.jobs,1):
                    self.title=f'{target.name}（{num}/{len(self.jobs)}）'
                    self.progress.emit(self.title)
                    self.written=(0,0)
                    self.report('创建本地索引工作目录')
                    with catalog_workspace() as tmp:
                        self.report('预检容量 · 整理索引' if dry else '生成索引与校验清单')
                        catalog=Catalog(tmp,manifest,info)
                        try:
                            image=Image(vol,catalog.entries,blocks,self.isInterruptionRequested,
                                        info.get('layout'),self.report)
                        except ValueError as exc:
                            raise ValueError(f'{vol}：{exc}') from exc
                        if dry:
                            continue
                        self.report('检查输出空间')
                        required=image.blocks*2048
                        free=shutil.disk_usage(target.parent).free
                        if required>free:
                            raise ValueError(f'输出空间不足，含 LBA 补零需 {required/2**30:.2f} GiB，剩余 {free/2**30:.2f} GiB。')
                        last=-1
                        def update(current,total):
                            nonlocal last
                            self.written=(current,total)
                            value=current*100//total
                            if value!=last:
                                self.percent.emit(value)
                                last=value
                        self.report('创建镜像文件',name=str(target))
                        with output_stream(target) as stream:
                            image.write(stream,update,catalog.feed)
                            self.report('回填校验清单并关闭文件')
                            catalog.finalize(stream,image)
                            self.report('保存镜像',name=str(target))
                        self.completed.append(target)
        except Exception as exc:
            self.error=str(exc) or type(exc).__name__
        self.done.emit(self.error)


class IsoDialog(QDialog):
    def __init__(self, parent, rows, imported=None):
        super().__init__(parent)
        self.setWindowTitle('生成 ISO 镜像')
        self.resize(940,745)
        self.imported=imported is not None
        if imported:
            self.root,self.files,rows,self.sources,self.folders=imported
        else:
            self.root,self.files,self.sources=parent.root,parent.files,None
            self.folders=[{} for _ in rows]
        self.layouts={}
        self.originals={}
        self.custom_icon=None
        self.rows = rows
        self.worker = Writer(self)
        self.form = QVBoxLayout(self)
        self.inputs = QWidget(self)
        layout = QVBoxLayout(self.inputs)
        self.form.addWidget(self.inputs)
        line = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItems(['全部光盘']+[f'仅第 {i+1:02} 张' for i in range(len(rows))])
        self.label = QLineEdit('NEW' if imported else 'DISC')
        line.addWidget(self.scope)
        line.addWidget(QLabel('卷名'))
        line.addWidget(self.label)
        layout.addLayout(line)
        layout.addWidget(QLabel('每张盘生成一个 UDF 2.50 镜像（2048 字节/扇区）。多盘方案中卷名和文件名自动添加 _01、_02 等盘号。'))
        layout.addWidget(QLabel('文件存入 data 目录。每盘 _INDEX/index.html 可搜索整套盘的文件名与路径，双击右栏可改路径。'))
        extra=QHBoxLayout()
        self.which=QComboBox()
        self.which.addItems([f'第 {i+1:02} 张' for i in range(len(rows))])
        extra.addWidget(QLabel('附加目录'))
        extra.addWidget(self.which)
        self.config=QPushButton('选择 par / dupe / tool')
        self.config.clicked.connect(self.configure)
        extra.addWidget(self.config)
        self.description=QLabel()
        extra.addWidget(self.description,1)
        self.medium=QComboBox()
        self.medium.addItems(['不限盘型']+list(dp.PRESETS))
        self.medium.setEditable(True)
        self.medium.setVisible(self.imported)
        self.medium.setToolTip('导入盘的目标盘型或可用容量，可编辑')
        if self.imported:
            extra.addWidget(QLabel('目标盘型'))
        extra.addWidget(self.medium)
        self.limits=[r[0] if r[4]!=0xffffffff*2048 else '不限盘型' for r in rows]
        self.medium.currentTextChanged.connect(self.set_limit)
        self.which.currentIndexChanged.connect(self.show_folders)
        self.scope.currentIndexChanged.connect(lambda i:self.which.setCurrentIndex(i-1) if i else None)
        self.show_folders()
        layout.addLayout(extra)
        self.model=Paths(self.files,rows)
        table=self.source_tree=QTreeWidget()
        table.setHeaderLabels(['源目录 / 文件','data 下的路径（双击修改）'])
        table.setUniformRowHeights(True)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setStyleSheet('QTreeWidget {background:white;border:1px solid #dbe4ed;} QTreeWidget::item {height:24px;} QTreeWidget::item:selected {background:#cfe4ff;color:#0d437c;}')
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.header().setSectionResizeMode(QHeaderView.Stretch)
        folders={}
        self.tree_rows=[]
        def folder(n,path):
            if (n,path) not in folders:
                parent,_,name=path.rpartition('/')
                base=folder(n,parent) if path else table.invisibleRootItem()
                item=QTreeWidgetItem(base,[name if path else f'第 {n+1:02} 张'])
                item.setIcon(0,table.style().standardIcon(QStyle.SP_DirIcon))
                item.setData(0,Qt.UserRole,n)
                folders[n,path]=item
            return folders[n,path]
        for i,(n,x) in enumerate(self.model.items):
            parent,_,name=self.files[x][0].rpartition('/')
            item=QTreeWidgetItem(folder(n,parent),[name,self.model.paths[x]])
            item.setData(0,Qt.UserRole,n)
            item.setData(1,Qt.UserRole,i)
            item.setFlags(item.flags()|Qt.ItemIsEditable)
            item.setToolTip(0,self.files[x][0])
            self.tree_rows.append(item)
        table.expandToDepth(1)
        def edit(item,col):
            if col==1 and item.data(1,Qt.UserRole) is not None:
                table.editItem(item,1)
        def sync_path(item,col):
            i=item.data(1,Qt.UserRole)
            if col==1 and i is not None and self.model.paths[self.model.items[i][1]]!=item.text(1):
                self.model.setData(self.model.index(i,2),item.text(1),Qt.EditRole)
        def sync_tree(index,*args):
            self.tree_rows[index.row()].setText(1,index.data())
        table.itemDoubleClicked.connect(edit)
        table.itemChanged.connect(sync_path)
        self.model.dataChanged.connect(sync_tree)
        table.itemClicked.connect(lambda item,col:self.which.setCurrentIndex(item.data(0,Qt.UserRole)))
        layout.addWidget(table)
        lba=QHBoxLayout()
        lba.addWidget(QLabel('编辑盘号'))
        self.disc=QComboBox()
        self.disc.addItems([f'第 {i+1:02} 张' for i in range(len(rows))])
        self.disc.currentIndexChanged.connect(self.which.setCurrentIndex)
        self.which.currentIndexChanged.connect(self.disc.setCurrentIndex)
        lba.addWidget(self.disc)
        edit=QPushButton('编辑文件 LBA / 换层点')
        edit.clicked.connect(self.edit_layout)
        lba.addWidget(edit)
        self.layout_status=QLabel()
        lba.addWidget(self.layout_status,1)
        reset=QPushButton('清除本盘布局')
        reset.clicked.connect(self.clear_layout)
        lba.addWidget(reset)
        self.which.currentIndexChanged.connect(self.show_layout)
        self.show_layout()
        layout.addLayout(lba)
        dates=QHBoxLayout()
        self.burn=QLineEdit(parse_date(''))
        self.reburn=QLineEdit()
        self.reburn.setPlaceholderText('留空不生成')
        for caption,field in [('刻录日期',self.burn),('重刻日期',self.reburn)]:
            dates.addWidget(QLabel(caption))
            dates.addWidget(field,1)
            today=QPushButton('今天')
            today.clicked.connect(lambda _,f=field:f.setText(parse_date('')))
            dates.addWidget(today)
        layout.addLayout(dates)
        self.note=QPlainTextEdit()
        self.note.setPlaceholderText('用户备注，将写入每张盘的 _INDEX/readme.txt')
        self.note.setFixedHeight(62)
        layout.addWidget(self.note)
        options=QHBoxLayout()
        self.sha=QCheckBox('追加 SHA-256（默认已含 CRC32）')
        self.icon=QCheckBox('加入光盘图标和 autorun.inf')
        options.addWidget(self.sha)
        options.addWidget(self.icon)
        self.pick_icon=QPushButton('自选 ICO')
        self.pick_icon.clicked.connect(self.select_icon)
        options.addWidget(self.pick_icon)
        layout.addLayout(options)
        self.status = QLabel('导入数据盘将重新生成索引，请另存新文件。' if imported else '请将镜像保存到源文件夹之外。')
        self.form.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0,100)
        self.bar.hide()
        self.form.addWidget(self.bar)
        self.action = QPushButton('选择保存目录并生成')
        self.action.setObjectName('primary')
        self.form.addWidget(self.action)
        self.action.clicked.connect(self.start)
        if imported:
            warning=QLabel('仅生成数据镜像。另存后不保留原盘引导，不能用作可启动安装盘。')
            warning.setStyleSheet('color:#a14708')
            layout.addWidget(warning)
        self.status.setTextFormat(Qt.PlainText)
        self.tick=QTimer(self)
        self.tick.setInterval(200)
        self.tick.timeout.connect(self.refresh_progress)
        self.worker.finished.connect(self.finish)

    def refresh_progress(self):
        w=self.worker
        stage,index,count,name,changed=w.detail
        current,total=w.written
        now=monotonic()
        if current!=self.last_bytes:
            self.last_bytes=current
            self.last_write=now
        idle=int(now-max(changed,self.last_write))
        label=f'{w.title}  ·  {stage}'
        if count:
            label+=f'  {index:,}/{count:,}'
        elif index:
            label+=f'  {index:,} 项'
        label+=f'  ·  已用 {int(now-self.started)} 秒'
        if idle>=10:
            label+=f'  ·  {idle} 秒无新进度'
        if w.isInterruptionRequested():
            label='正在取消，等待当前读写结束  ·  '+label
        self.status.setText(label)
        self.status.setToolTip(name)
        if total:
            self.bar.setRange(0,10000)
            self.bar.setValue(current*10000//total)
            self.bar.setFormat(f'{current/total:.2%}    {current/2**20:,.2f} / {total/2**20:,.2f} MiB')
        else:
            self.bar.setRange(0,0)
            self.bar.setFormat('')


    def select_icon(self):
        file,_=QFileDialog.getOpenFileName(self,'选择光盘图标','','光盘图标 (*.ico)')
        if file:
            self.custom_icon=Path(file)
            self.icon.setChecked(True)
            self.pick_icon.setText('已选 ICO')
            self.pick_icon.setToolTip(file)

    def set_limit(self,value):
        self.limits[self.which.currentIndex()]=value

    def show_folders(self):
        i=self.which.currentIndex()
        values=self.folders[i]
        self.description.setText('、'.join(values) or '本盘未添加')
        self.description.setTextFormat(Qt.PlainText)
        self.description.setToolTip('\n'.join(f'/{k}  ←  {v}' for k,v in values.items()))
        self.medium.blockSignals(True)
        self.medium.setCurrentText(self.limits[i])
        self.medium.blockSignals(False)

    def configure(self):
        i=self.which.currentIndex()
        dlg=disc_folders.FolderDialog(self,self.folders[i])
        dlg.setWindowTitle(f'第 {i+1:02} 张盘 · 根目录')
        if dlg.exec_():
            self.folders[i]=dlg.values()
            self.show_folders()

    def jobs(self,out,selected,preview=False):
        return jobs_for(*self.job_args(out,selected,preview))

    def job_args(self,out,selected,preview=False):
        rows=list(self.rows)
        if self.imported:
            for i,value in enumerate(self.limits):
                row=rows[i]
                if value!=row[0]:
                    cap=0xffffffff*2048 if value=='不限盘型' else dp.capacity(value)
                    rows[i]=(value,row[1],cap,row[3],cap)
        return (self.root,self.files,rows,list(self.model.paths),
                                    self.label.text().strip(),selected,
                                    out,self.burn.text(),self.reburn.text(),self.note.toPlainText(),
                                    self.sha.isChecked(),(self.custom_icon or Path(__file__).with_name('disc.ico')) if self.icon.isChecked() else None,
                                    self.folders,self.sources,preview)

    def show_layout(self):
        self.layout_status.setText('已应用自定义 LBA' if self.which.currentIndex() in self.layouts else '默认连续写入')

    def clear_layout(self):
        self.layouts.pop(self.which.currentIndex(),None)
        self.show_layout()

    def edit_layout(self):
        i=self.which.currentIndex()
        try:
            _,vol,limit,manifest,info=self.jobs(Path.cwd(),i,True)[0]
            if limit>=0xffffffff:
                raise ValueError('请先选择目标盘型或填写实际可用容量。')
            with catalog_workspace() as tmp:
                catalog=Catalog(tmp,manifest,info)
                image=Image(vol,catalog.entries,limit)
            previous=self.layouts.get(i)
            if previous and previous[0]!=image.signature:
                QMessageBox.information(self,'布局已变化','文件、索引或盘型发生变化，将重新计算布局。')
            dialog=Editor(self,image,info['media'],previous,self.originals.get(i))
            pending=self.source_tree.selectedItems()
            selected=set()
            while pending:
                node=pending.pop()
                if node.data(0,Qt.UserRole)!=i:
                    continue
                index=node.data(1,Qt.UserRole)
                if index is None:
                    pending.extend(node.child(j) for j in range(node.childCount()))
                else:
                    selected.add(self.model.items[index][1])
            if selected:
                tree=dialog.table
                tree.blockSignals(True)
                tree.clearSelection()
                for j,x in enumerate(self.rows[i][3]):
                    if x in selected:
                        tree.rows[j].setSelected(True)
                tree.blockSignals(False)
                dialog.select()
            if dialog.exec_():
                self.layouts[i]=dialog.layout_data
                self.show_layout()
            dialog.deleteLater()
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,'无法编辑 LBA',str(exc))

    def start(self):
        if self.tick.isActive():
            self.worker.requestInterruption()
            self.action.setEnabled(False)
            self.action.setText('正在取消…')
            self.refresh_progress()
            return
        try:
            parse_date(self.burn.text())
            parse_date(self.reburn.text(),True)
        except ValueError as e:
            QMessageBox.warning(self,'请检查日期',str(e))
            return
        folder = QFileDialog.getExistingDirectory(self,'选择 ISO 保存目录')
        if not folder:
            return
        try:
            out = Path(folder).resolve()
            if out.is_relative_to(self.root):
                raise ValueError('为避免下一次扫描包含生成的镜像，请在源目录之外保存。')
            self.worker.request=(self.job_args(out,self.scope.currentIndex()-1),dict(self.layouts))
        except (ValueError,OSError) as e:
            QMessageBox.warning(self,'请检查设置',str(e))
            return
        self.inputs.setEnabled(False)
        self.last_write=self.started=monotonic()
        self.last_bytes=0
        self.worker.title='准备生成'
        self.worker.written=(0,0)
        self.worker.detail=('整理文件清单',0,0,'',self.started)
        self.refresh_progress()
        self.tick.start()
        self.bar.show()
        self.action.setText('取消生成')
        self.worker.start()

    def finish(self):
        self.tick.stop()
        self.action.setEnabled(True)
        error=self.worker.error
        self.inputs.setEnabled(True)
        self.bar.hide()
        self.action.setText('选择保存目录并生成')
        self.status.setText(f'已生成 {len(self.worker.completed)} 个镜像')
        if error:
            QMessageBox.warning(self,'生成中止',error)
        else:
            QMessageBox.information(self,'生成完成',f'已保存 {len(self.worker.completed)} 个镜像到\n{self.worker.completed[0].parent}')
            self.accept()

    def reject(self):
        if not self.tick.isActive():
            super().reject()


