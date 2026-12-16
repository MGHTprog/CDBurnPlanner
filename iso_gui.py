"""Create data ISOs with the standalone UDF 2.50 writer without modifying the source tree."""
from udf_writer import Image
import disc_folders
import disc_planner as dp
from disc_index import Catalog,parse_date
from PyQt5.QtWidgets import QCheckBox,QPlainTextEdit
import tempfile
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, pyqtSignal, QAbstractTableModel, QModelIndex
from PyQt5.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QComboBox, QTableView, QHeaderView,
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


def jobs_for(root, files, rows, paths, label, selected, output, burn="", reburn="", note="", sha=False, icon=None, folders=None, sources=None):
    suffix = len(rows)>1
    if not label or len(label.encode('utf-16-be')) > (24 if suffix else 30) or any(
            c in '<>:"/\\|?*' or ord(c)<32 for c in label) or label.endswith('.'):
        raise ValueError('卷名请输入 1～15 个常用字符，多盘方案最多 12 个，不能包含路径符号。')
    volumes=[label+(f'_{i+1:02}' if suffix else '') for i in range(len(rows))]
    paths=['data/'+checked_path(x) for x in paths]
    items=[(n,paths[x],files[x][1]) for n,row in enumerate(rows) for x in row[3]]
    extra=[]
    for i,values in enumerate(folders or [{} for _ in rows]):
        for folder in values.values():
            if output.resolve().is_relative_to(Path(folder).resolve()):
                raise ValueError('请在附加文件夹之外保存 ISO。')
        try:
            entries=disc_folders.collect(values)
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
        if wanted and (target.exists() or target.is_reserved()):
            raise ValueError(f'文件名已存在或不可用，请修改卷名或更换输出目录。\n{target}')
        manifest, seen, dirs = [], set(), set()
        for x in group:
            name,size,_ = files[x]
            src = sources[x] if sources else root / name
            if wanted and src.stat().st_size != size:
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


class Writer(QThread):
    progress = pyqtSignal(str)
    percent = pyqtSignal(int)
    done = pyqtSignal(str)

    def run(self):
        self.completed = []
        try:
            if len(self.jobs)>1:
                for target,vol,blocks,manifest,info in self.jobs:
                    self.progress.emit(f'检查容量  ·  {vol}')
                    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                        test=Catalog(tmp,manifest,info)
                        try:
                            Image(vol,test.entries,blocks,self.isInterruptionRequested)
                        except ValueError as exc:
                            raise ValueError(f'{vol}：{exc}') from exc
            for target,vol,blocks,manifest,info in self.jobs:
                if self.isInterruptionRequested():
                    raise RuntimeError('已取消生成')
                self.progress.emit(f'正在生成 {target.name}（{len(self.completed)+1}/{len(self.jobs)}）')
                with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                    part = Path(tmp)/'image.part'
                    self.percent.emit(0)
                    catalog = Catalog(tmp,manifest,info)
                    image = Image(vol,catalog.entries,blocks,self.isInterruptionRequested)
                    last = -1
                    def update(current,total):
                        nonlocal last
                        value = current*100//total
                        if value!=last:
                            self.percent.emit(value)
                            last = value
                    with part.open('xb') as stream:
                        image.write(stream,update,catalog.feed)
                        catalog.finalize(stream,image)
                    image.check()
                    if target.exists():
                        raise FileExistsError(str(target))
                    part.rename(target)
                    self.completed.append(target)
        except Exception as exc:
            self.done.emit(str(exc))
        else:
            self.done.emit('')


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
        table = QTableView()
        self.model = Paths(self.files,rows)
        table.setModel(self.model)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Fixed)
        table.setColumnWidth(0,60)
        layout.addWidget(table)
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
        self.status = QLabel('导入数据盘将重新生成索引，启动信息不会保留。请另存新文件。' if imported else '请将镜像保存到源文件夹之外。')
        self.form.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0,100)
        self.bar.hide()
        self.form.addWidget(self.bar)
        self.action = QPushButton('选择保存目录并生成')
        self.action.setObjectName('primary')
        self.form.addWidget(self.action)
        self.action.clicked.connect(self.start)
        self.worker.progress.connect(self.status.setText)
        self.worker.percent.connect(self.bar.setValue)
        self.worker.done.connect(self.finish)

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

    def start(self):
        if self.worker.isRunning():
            self.worker.requestInterruption()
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
            rows=list(self.rows)
            if self.imported:
                for i,value in enumerate(self.limits):
                    row=rows[i]
                    if value!=row[0]:
                        cap=0xffffffff*2048 if value=='不限盘型' else dp.capacity(value)
                        rows[i]=(value,row[1],cap,row[3],cap)
            self.worker.jobs = jobs_for(self.root,self.files,rows,self.model.paths,
                                        self.label.text().strip(),self.scope.currentIndex()-1,
                                        out,self.burn.text(),self.reburn.text(),self.note.toPlainText(),
                                        self.sha.isChecked(),(self.custom_icon or Path(__file__).with_name('disc.ico')) if self.icon.isChecked() else None,
                                        self.folders,self.sources)
        except (ValueError,OSError) as e:
            QMessageBox.warning(self,'请检查设置',str(e))
            return
        self.inputs.setEnabled(False)
        self.bar.show()
        self.action.setText('取消生成')
        self.worker.start()

    def finish(self, error):
        self.worker.wait()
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
        if not self.worker.isRunning():
            super().reject()


