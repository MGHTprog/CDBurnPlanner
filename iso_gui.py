"""Create data ISOs through Windows IMAPI2 without modifying the source tree."""
import subprocess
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
            return ['盘号','源文件','ISO 内路径（双击修改）'][col]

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


def jobs_for(root, files, rows, paths, label, selected, output):
    suffix = selected < 0 and len(rows)>1
    if not label or len(label.encode('utf-16-be')) > (24 if suffix else 30) or any(
            c in '<>:"/\\|?*' or ord(c)<32 for c in label) or label.endswith('.'):
        raise ValueError('卷名请输入 1～15 个常用字符，批量生成时最多 12 个，不能包含路径符号。')
    jobs = []
    for n,(_,_,cap,group,raw) in enumerate(rows):
        if selected >= 0 and n!=selected:
            continue
        vol = label + (f'_{n+1:02}' if suffix else '')
        if len(vol.encode('utf-16-be'))>30:
            raise ValueError('加盘号后卷名过长，请缩短卷名。')
        target = output / (vol+'.iso')
        if target.exists() or target.is_reserved():
            raise ValueError(f'文件名已存在或不可用，请修改卷名或更换输出目录。\n{target}')
        manifest, seen, dirs = [], set(), set()
        for x in group:
            name,size,_ = files[x]
            src = root / name
            if src.stat().st_size != size:
                raise ValueError(f'源文件大小已变化，请重新分盘。\n{name}')
            dest = checked_path(paths[x])
            key = dest.casefold()
            parents = {key[:i] for i,c in enumerate(key) if c=='/'}
            if key in seen or key in dirs or parents & seen:
                raise ValueError(f'第 {n+1} 张镜像内路径冲突\n{dest}')
            seen.add(key)
            dirs.update(parents)
            manifest.append(f'{src}\t{dest}\n')
        jobs.append((target,vol,raw//2048,''.join(manifest)))
    return jobs


class Writer(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(str)

    def run(self):
        self.process = None
        self.completed = []
        try:
            for target,vol,blocks,manifest in self.jobs:
                if self.isInterruptionRequested():
                    raise RuntimeError('已取消生成')
                self.progress.emit(f'正在生成 {target.name}（{len(self.completed)+1}/{len(self.jobs)}）')
                with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                    part = Path(tmp)/'image.part'
                    cmd = [str(Path(__file__).with_name('IsoWriter.exe')),str(part),vol,str(blocks)]
                    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=subprocess.PIPE,
                                          stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW) as p:
                        self.process = p
                        if self.isInterruptionRequested():
                            p.terminate()
                        _,err = p.communicate(manifest.encode())
                        self.process = None
                        if self.isInterruptionRequested():
                            raise RuntimeError('已取消生成')
                        if p.returncode:
                            raise RuntimeError(err.decode('utf8','replace').strip() or '生成失败，请检查磁盘空间和预留容量。')
                    part.rename(target)
                    self.completed.append(target)
        except Exception as exc:
            self.done.emit(str(exc))
        else:
            self.done.emit('')


class IsoDialog(QDialog):
    def __init__(self, parent, rows):
        super().__init__(parent)
        self.setWindowTitle('生成 ISO 镜像')
        self.resize(820,550)
        self.rows = rows
        self.worker = Writer(self)
        self.form = QVBoxLayout(self)
        self.inputs = QWidget(self)
        layout = QVBoxLayout(self.inputs)
        self.form.addWidget(self.inputs)
        line = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItems(['全部光盘']+[f'仅第 {i+1:02} 张' for i in range(len(rows))])
        self.label = QLineEdit('DISC')
        line.addWidget(self.scope)
        line.addWidget(QLabel('卷名'))
        line.addWidget(self.label)
        layout.addLayout(line)
        layout.addWidget(QLabel('每张盘生成一个 UDF 镜像。多盘一起生成时卷名和文件名自动添加 _01、_02 等盘号。'))
        layout.addWidget(QLabel('默认保留源目录结构。可双击右栏指定位置，例如 资料/说明书.pdf。'))
        table = QTableView()
        self.model = Paths(parent.files,rows)
        table.setModel(self.model)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Fixed)
        table.setColumnWidth(0,60)
        layout.addWidget(table)
        self.status = QLabel('请将镜像保存到源文件夹之外。')
        self.form.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0,0)
        self.bar.hide()
        self.form.addWidget(self.bar)
        self.action = QPushButton('选择保存目录并生成')
        self.action.setObjectName('primary')
        self.form.addWidget(self.action)
        self.action.clicked.connect(self.start)
        self.worker.progress.connect(self.status.setText)
        self.worker.done.connect(self.finish)

    def start(self):
        if self.worker.isRunning():
            self.worker.requestInterruption()
            p = getattr(self.worker,'process',None)
            if p and p.poll() is None:
                p.terminate()
            return
        folder = QFileDialog.getExistingDirectory(self,'选择 ISO 保存目录')
        if not folder:
            return
        owner = self.parent()
        try:
            out = Path(folder).resolve()
            if out.is_relative_to(owner.root):
                raise ValueError('为避免下一次扫描包含生成的镜像，请在源目录之外保存。')
            self.worker.jobs = jobs_for(owner.root,owner.files,self.rows,self.model.paths,
                                        self.label.text().strip(),self.scope.currentIndex()-1,
                                        out)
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


