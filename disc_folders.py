"""Optional folders placed directly in the root of data discs."""
from pathlib import Path
from PyQt5.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,
                             QPushButton,QFileDialog,QDialogButtonBox)
import disc_planner as dp

NAMES=('par','dupe','tool')


def collect(paths,report=None):
    entries=[]
    for name in NAMES:
        if not paths.get(name):
            continue
        root=Path(paths[name]).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError(f'{name} 请选择文件夹')
        on_file=(lambda n,path:report('扫描附加目录',n,0,path)) if report else None
        for i,(rel,size,_) in enumerate(dp.scan(root,on_file=on_file),1):
            if report:
                report('核对附加目录',i,0,rel)
            src=root/rel
            if not src.resolve().is_relative_to(root):
                raise ValueError(f'附加文件指向目录之外：{src}')
            entries.append((src,name+'/'+rel,size))
    return entries


class FolderDialog(QDialog):
    def __init__(self,parent,values):
        super().__init__(parent)
        self.setWindowTitle('光盘根目录')
        self.setMinimumWidth(670)
        form=QVBoxLayout(self)
        form.addWidget(QLabel('选择本地文件夹，保留内部目录结构。未选择的目录不会写入。'))
        self.fields={}
        for name in NAMES:
            row=QHBoxLayout()
            label=QLabel('/'+name)
            label.setFixedWidth(58)
            field=QLineEdit(values.get(name,''))
            field.setClearButtonEnabled(True)
            field.setPlaceholderText('可选 · 选择或粘贴文件夹路径')
            self.fields[name]=field
            browse=QPushButton('选择文件夹')
            browse.clicked.connect(lambda _,f=field,n=name:self.pick(f,n))
            row.addWidget(label)
            row.addWidget(field)
            row.addWidget(browse)
            form.addLayout(row)
        actions=QDialogButtonBox()
        actions.addButton('确定',QDialogButtonBox.AcceptRole)
        actions.addButton('取消',QDialogButtonBox.RejectRole)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        form.addWidget(actions)

    def pick(self,field,name):
        folder=QFileDialog.getExistingDirectory(self,'选择 /'+name+' 对应的文件夹',field.text())
        if folder:
            field.setText(folder)

    def values(self):
        return {n:f.text().strip().strip('"') for n,f in self.fields.items() if f.text().strip()}
