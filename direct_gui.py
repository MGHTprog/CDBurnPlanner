"""Open an existing image without extraction or importing it into a new plan."""
from pathlib import Path
import shutil
from PyQt5.QtCore import QThread, pyqtSignal, Qt
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QLabel, QPushButton,
                             QProgressBar, QFileDialog, QMessageBox)
from iso_direct import Disc
from iso_gui import output_stream
from lba_editor import Editor


class Task(QThread):
    progress=pyqtSignal(int)
    stage=pyqtSignal(str)

    def run(self):
        self.error=''
        self.result=None
        try:
            self.result=self.work(self)
        except Exception as exc:
            self.error=str(exc) or type(exc).__name__


class Wait(QDialog):
    def __init__(self,parent,title,work):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        form=QVBoxLayout(self)
        label=QLabel(title)
        form.addWidget(label)
        bar=QProgressBar()
        bar.setRange(0,0)
        form.addWidget(bar)
        self.cancel=QPushButton('取消')
        form.addWidget(self.cancel)
        self.task=Task(self)
        self.task.work=work
        self.task.stage.connect(label.setText)
        self.bar=bar
        self.task.progress.connect(self.update_bar)
        self.task.finished.connect(self.accept)
        self.cancel.clicked.connect(self.reject)

    def update_bar(self,value):
        self.bar.setRange(0,1000)
        self.bar.setValue(value)

    def reject(self):
        self.task.requestInterruption()
        self.cancel.setText('正在取消…')
        self.cancel.setEnabled(False)

    def execute(self):
        self.task.start()
        self.exec_()
        self.task.wait()
        if self.task.error:
            QMessageBox.warning(self.parent(),self.windowTitle(),self.task.error)
        self.deleteLater()
        return self.task.result


def save_copy(task,disc,target,starts):
    if target.exists():
        raise ValueError('为保护原镜像，请使用新的文件名。')
    disc.validate(starts)
    required=disc.stat.st_size if starts==disc.starts else disc.output_blocks(starts)*2048
    if shutil.disk_usage(target.parent).free<required:
        raise ValueError(f'输出盘空间不足，需要 {required/2**30:.2f} GiB。')
    last=-1
    def progress(pos,total):
        nonlocal last
        value=pos*1000//total
        if value!=last:
            task.progress.emit(value)
            last=value
    with output_stream(target) as stream:
        disc.save(stream,starts,progress,task.isInterruptionRequested)
        stream.flush()
        if starts!=disc.starts:
            task.stage.emit('核对目录树和目标 LBA…')
            check=Disc(stream.name,task.isInterruptionRequested)
            if (check.names!=disc.names or check.dirs!=disc.dirs or check.lengths!=disc.lengths
                    or check.starts!=starts or check.reason):
                raise ValueError('另存校验失败，目录或实际 LBA 与预期不符')
        if task.isInterruptionRequested():
            raise InterruptedError('已取消另存')
    return True


class DirectEditor(Editor):
    def __init__(self,parent,disc):
        super().__init__(parent,disc,disc.media)
        self.setWindowTitle('打开 ISO  ·  '+disc.label+'  ·  保留原目录结构')
        self.layout().insertWidget(0,QLabel('直接编辑原镜像副本，不解包、不添加索引。灰色条目已锁定。盘型按镜像大小估计，请核对目标盘型和换层点。'))

    def accept(self):
        if not self.confirm_layout():
            return
        disc=self.direct
        if self.starts!=disc.starts and disc.boot:
            if QMessageBox.question(self,'含启动目录','已锁定识别到的启动文件。移动其他文件仍可能影响启动程序使用的固定地址，继续另存吗？',
                                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
        name,_=QFileDialog.getSaveFileName(self,'另存为新 ISO',str(disc.path.with_name(disc.path.stem+'_编辑.iso')),
                                          'ISO 镜像 (*.iso)',options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return
        target=Path(name)
        if target.suffix.lower()!='.iso':
            target=Path(name+'.iso')
        starts=list(self.starts)
        if Wait(self,'另存 ISO',lambda task:save_copy(task,disc,target,starts)).execute():
            QMessageBox.information(self,'另存完成',f'已保存到\n{target}\n原镜像未修改。')
            QDialog.accept(self)


def open_direct(parent,path=None):
    if not path:
        path,_=QFileDialog.getOpenFileName(parent,'打开 ISO · 保留原目录结构','','ISO 镜像 (*.iso)')
    if path:
        disc=Wait(parent,'读取 ISO 目录和 LBA…',lambda t:Disc(path,t.isInterruptionRequested)).execute()
        if disc:
            dialog=DirectEditor(parent,disc)
            dialog.exec_()
            dialog.deleteLater()
