"""Read ISO/UDF data discs into a temporary workspace for editing."""
import os
import shutil
import subprocess
import tempfile
import json
from pathlib import Path
from PyQt5.QtCore import QThread,pyqtSignal
import disc_planner as dp
from disc_folders import NAMES
from iso_positions import original_lbas


def find_reader():
    for base in (os.environ.get('ProgramFiles'),os.environ.get('ProgramFiles(x86)')):
        if base:
            for folder in ('7-Zip','7-Zip-Zstandard'):
                exe=Path(base)/folder/'7z.exe'
                if exe.is_file():
                    return str(exe)
    if shutil.which('7z.exe'):
        return shutil.which('7z.exe')
    raise ValueError('导入 ISO 需要安装 7-Zip。也可先手动挂载，再选择光盘目录。')


class Importer(QThread):
    progress=pyqtSignal(str)
    def __init__(self,parent,paths):
        super().__init__(parent)
        self.paths=paths
        self.workspace=None
        self.error=''
        self.result=None
        self.originals={}

    def execute(self,cmd):
        with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW) as process:
            while True:
                try:
                    out,err=process.communicate(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    if self.isInterruptionRequested():
                        process.terminate()
                        process.communicate()
                        raise InterruptedError('已取消导入')
            if process.returncode:
                raise ValueError('无法读取 ISO。'+err.decode('utf8','replace')[:350])
            return out.decode('utf8','replace')

    def run(self):
        try:
            reader=find_reader()
            self.workspace=tempfile.TemporaryDirectory(prefix='CDBurnPlanner-')
            work=Path(self.workspace.name)
            files,rows,sources,folders=[],[],[],[]
            for i,iso in enumerate(self.paths):
                if self.isInterruptionRequested():
                    raise InterruptedError('已取消导入')
                self.progress.emit(f'正在导入 {i+1}/{len(self.paths)}  ·  {Path(iso).name}')
                root=work/str(i)
                root.mkdir()
                listing=self.execute([reader,'l','-slt','-sccUTF-8','--',iso])
                if not any(t in listing.splitlines() for t in ('Type = Udf','Type = Iso')):
                    raise ValueError('只支持 UDF 或 ISO9660 数据镜像。')
                total=0
                for line in listing.splitlines():
                    if line.startswith('Size = ') and line[7:].strip().isdigit():
                        total+=int(line[7:])
                    if line.startswith(('Symbolic Link = ','Hard Link = ')) and line.split(' = ',1)[1]:
                        raise ValueError('请使用不含链接的数据镜像。')
                if total>shutil.disk_usage(root).free:
                    raise ValueError('系统临时目录可用空间不足，无法展开镜像。')
                self.execute([reader,'x','-aos','-sccUTF-8','-bd','-bso0','-o'+str(root),'--',iso])
                for p in root.rglob('*'):
                    if p.is_symlink() or not p.resolve().is_relative_to(root):
                        raise ValueError('镜像内存在指向外部的路径。')
                info=root/'_INDEX'/'disc_info.json'
                known=info.is_file() and (root/'data').is_dir()
                media='导入 ISO'
                raw=0xffffffff*2048
                if known:
                    try:
                        meta=json.loads(info.read_text(encoding='utf-8-sig'))
                        media=str(meta.get('media',media))
                        raw=int(meta.get('capacity_bytes') or dp.capacity(media))
                    except (ValueError,AttributeError,TypeError):
                        pass
                starts=original_lbas(iso,self.isInterruptionRequested)
                self.originals[i]={}
                extras={name:str(root/name) for name in NAMES if (root/name).is_dir()}
                folders.append(extras)
                group=[]
                for rel,size,blocks in dp.scan(root):
                    first=rel.split('/')[0]
                    dest=rel if known or first in extras else 'data/'+rel
                    if rel.casefold() in starts:
                        self.originals[i][dest.casefold()]=starts[rel.casefold()]
                    if first in extras:
                        continue
                    if known and (first=='_INDEX' or rel in ('autorun.inf','disc.ico')):
                        continue
                    group.append(len(files))
                    sources.append(root/rel)
                    files.append((rel.removeprefix('data/') if known else rel,size,blocks))
                if not group:
                    raise ValueError(f'{Path(iso).name} 中没有可导入的数据文件')
                used=sum(files[x][2]*2048 for x in group)
                rows.append((media,used,raw,group,raw))
            self.result=(work,files,rows,sources,folders)
        except Exception as exc:
            self.error=str(exc)
